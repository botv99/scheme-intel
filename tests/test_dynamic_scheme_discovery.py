"""
Comprehensive Test Suite for Dynamic Scheme Stock Discovery Engine.
Verifies all 8 user requirements:
1. Automated web and ingestion source scraping for scheme contracts/bulk orders.
2. Dynamic discovery and addition of high-growth picks to GOBARdhan, Samudra Manthan, or new schemes.
3. 5-Factor quantitative benchmark algorithm (Relevance, News, Contract, Growth, AI Deterministic).
4. Confidential audit logging with strict Admin vs Regular User access control.
5. Admin Telegram notification with interactive [YES / NO] approval inline keyboard.
6. Deterministic benchmark evaluation with threshold gating.
7. Scraping integration across all previously configured ingestion layer websites.
8. Approved stock accessibility in watchlist, snapshot, and research identically to core stocks.
9. Weekly Wednesday schedule gating and force override.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from scheme_intel.discovery.models import (
    CandidateStock,
    ContractDetails,
    NewsCitation,
    WatchlistProposal,
    BenchmarkScoreBreakdown,
)
from scheme_intel.discovery.benchmark import SchemeBenchmarkEngine, DEFAULT_BENCHMARK_THRESHOLD
from scheme_intel.discovery.store import DynamicDiscoveryStore
from scheme_intel.discovery.scanner import SchemeDiscoveryScanner, INDIAN_LISTED_BENEFICIARIES
from scheme_intel.discovery.notifier import render_proposal_admin_card, get_proposal_inline_keyboard, DiscoveryAdminNotifier
from scheme_intel.discovery.schedule import is_wednesday_ist, should_run_discovery
from scheme_intel.discovery.engine import SchemeDiscoveryEngine
from scheme_intel.schemes.registry import SchemeRegistry
from scheme_intel.schemes.models import SchemeConfig, SchemeStock
from scheme_intel.delivery.telegram_router import TelegramMessageRouter
from scheme_intel.intelligence_memory.retrieval import FastIntelligenceRetriever
from scheme_intel.db import SchemeIntelDB


@pytest.fixture
def test_db(tmp_path):
    """Clean SQLite database with schema initialized."""
    db_file = tmp_path / "test_discovery.db"
    db = SchemeIntelDB(db_path=db_file)
    db.connect()
    return db


@pytest.fixture
def discovery_store(test_db):
    """DynamicDiscoveryStore using temporary database."""
    return DynamicDiscoveryStore(db=test_db)


# ---------------------------------------------------------------------------------
# 1. Benchmark Algorithm Tests (Requirements 3 & 6)
# ---------------------------------------------------------------------------------

def test_benchmark_engine_scoring_dimensions():
    """Verify 5-factor scoring model components and maximums."""
    engine = SchemeBenchmarkEngine(threshold=70.0)

    # Candidate with direct EPC contract, high news, and large tender
    candidate = CandidateStock(
        symbol="ADVAIT.NS",
        name="Advait Infratech Limited",
        scheme_id="gobardhan",
        relationship_type="EPC",
        sectors=["Power", "Bio-Energy"],
        contract=ContractDetails(
            title="Setting up 5 CBG plants under SATAT scheme",
            value_cr=550.0,
            contracting_agency="MoPNG / State PSU",
            scope="Turnkey EPC implementation for SATAT CBG production",
            source_url="https://eprocure.gov.in/tenders/cbg_001",
        ),
        news=[
            NewsCitation(source="PIB MoPNG", title="Advait bags ₹550 Cr CBG contracts", tier=1),
            NewsCitation(source="Mint", title="Advait Infratech expands bio-energy order book", tier=2),
        ],
        growth_thesis="Massive capacity expansion in bio-energy with multi-year offtake guarantee under SATAT.",
    )

    passed, bd = engine.evaluate(candidate)

    # Assert individual scoring constraints
    assert 0.0 <= bd.scheme_relevance <= 25.0
    assert bd.scheme_relevance >= 20.0  # EPC + keywords
    assert 0.0 <= bd.news_coverage <= 20.0
    assert bd.news_coverage >= 10.0  # Tier 1 + Tier 2
    assert 0.0 <= bd.contract_value <= 25.0
    assert bd.contract_value == 23.0  # >= 500 Cr
    assert 0.0 <= bd.growth_potential <= 15.0
    assert bd.growth_potential >= 10.0
    assert 0.0 <= bd.ai_deterministic <= 15.0
    assert bd.ai_deterministic >= 11.0

    # Total score and threshold
    assert bd.total_score >= 70.0
    assert passed is True


def test_benchmark_engine_rejects_sub_benchmark_stock():
    """Verify candidate below 70 threshold fails benchmark."""
    engine = SchemeBenchmarkEngine(threshold=70.0)

    # Weak candidate: no contract, no news, vague alignment
    weak_cand = CandidateStock(
        symbol="WEAK.NS",
        name="Weak Speculative Corp",
        scheme_id="gobardhan",
        relationship_type="BENEFICIARY",
        sectors=["General"],
        contract=None,
        news=[],
        growth_thesis="Looking into biogas possibilities.",
    )

    passed, bd = engine.evaluate(weak_cand)
    assert bd.total_score < 70.0
    assert passed is False


# ---------------------------------------------------------------------------------
# 2. Scanner & Web Ingestion Tests (Requirements 1, 2, & 7)
# ---------------------------------------------------------------------------------

def test_scanner_detects_candidate_and_skips_existing_stocks():
    """Verify scanner extracts listed candidates from text while filtering existing watchlist members."""
    SchemeRegistry.ensure_defaults()
    scanner = SchemeDiscoveryScanner()

    # Praj is already in GOBARdhan watchlist -> MUST be skipped
    # Advait Infratech is NOT in GOBARdhan watchlist -> MUST be discovered
    mock_articles = [
        {
            "source": "PIB MoPNG",
            "title": "Praj Industries bags CBG consultancy contract for SATAT",
            "summary": "Praj Industries continues leading bio-energy technology.",
            "url": "https://pib.gov.in/praj",
            "tier": 1,
        },
        {
            "source": "Financial Express",
            "title": "Advait Infratech wins ₹420 Cr CBG EPC order under GOBARdhan scheme",
            "summary": "Advait Infratech secures major turnkey order for 4 CBG plants under SATAT.",
            "url": "https://financialexpress.com/advait_cbg",
            "tier": 2,
        },
    ]

    candidates = scanner.scan_for_scheme("gobardhan", custom_web_articles=mock_articles)

    candidate_symbols = [c.symbol for c in candidates]
    # Advait detected
    assert "ADVAIT.NS" in candidate_symbols
    # Praj skipped because already in core watchlist
    assert "PRAJIND.NS" not in candidate_symbols

    advait = next(c for c in candidates if c.symbol == "ADVAIT.NS")
    assert advait.contract is not None
    assert advait.contract.value_cr == 420.0
    assert len(advait.news) >= 1


# ---------------------------------------------------------------------------------
# 3. Confidential Audit & Access Control Tests (Requirement 4)
# ---------------------------------------------------------------------------------

def test_confidential_audit_segregates_admin_from_regular_user(discovery_store):
    """Verify regular users receive only public summaries while admin gets unredacted audit details."""
    bd = BenchmarkScoreBreakdown(
        scheme_relevance=22.0,
        news_coverage=17.0,
        contract_value=23.0,
        growth_potential=13.0,
        ai_deterministic=12.0,
        total_score=87.0,
        ai_notes="Zero legal or insolvency red flags; robust statutory SATAT offtake guarantee.",
    )
    proposal = WatchlistProposal(
        proposal_id="PROP-GOB-ATGL-20261007",
        scheme_id="gobardhan",
        symbol="ATGL.NS",
        name="Adani Total Gas Limited",
        benchmark_score=87.0,
        score_breakdown=bd,
        contract_value_cr=750.0,
        contract_details=ContractDetails(
            title="Commissioning 10 CBG plants under SATAT",
            value_cr=750.0,
            contracting_agency="City Gas Distribution Authority",
            source_url="https://example.com/atgl",
        ),
        growth_thesis="Aggressive CBG distribution rollout.",
        ai_reasoning="INTERNAL AUDIT: Proprietary score 87/100. Strongest balance sheet among CGD players.",
        public_rationale="Major city gas distributor commissioning large-scale CBG plants under GOBARdhan.",
        status="APPROVED",
        proposed_at="2026-10-07T10:00:00Z",
    )
    discovery_store.save_proposal(proposal)

    # 1. Regular User Access: Strictly masked
    user_report = discovery_store.get_confidential_audit("ATGL.NS", is_admin=False)
    assert user_report.is_admin_view is False
    assert user_report.public_rationale != ""
    assert user_report.confidential_ai_reasoning is None  # MASKED
    assert user_report.benchmark_score is None  # MASKED
    assert user_report.score_breakdown is None  # MASKED
    assert user_report.contract_value_cr is None  # MASKED

    # 2. Admin Access: Full unredacted intelligence
    admin_report = discovery_store.get_confidential_audit("ATGL.NS", is_admin=True)
    assert admin_report.is_admin_view is True
    assert admin_report.benchmark_score == 87.0
    assert admin_report.contract_value_cr == 750.0
    assert "INTERNAL AUDIT" in admin_report.confidential_ai_reasoning
    assert admin_report.score_breakdown["scheme_relevance"] == 22.0


# ---------------------------------------------------------------------------------
# 4. Admin Approval & Dynamic Watchlist Integration (Requirements 5 & 8)
# ---------------------------------------------------------------------------------

def test_admin_approval_adds_stock_to_scheme_and_retrieval(discovery_store):
    """Verify approving a proposal immediately adds the stock to SchemeRegistry and retriever."""
    SchemeRegistry.ensure_defaults()
    scfg = SchemeRegistry.get("gobardhan")
    initial_count = len(scfg.watchlist)

    bd = BenchmarkScoreBreakdown(
        scheme_relevance=21.0, news_coverage=16.0, contract_value=20.0,
        growth_potential=12.0, ai_deterministic=12.0, total_score=81.0,
    )
    proposal = WatchlistProposal(
        proposal_id="PROP-GOB-ADVAIT-TEST",
        scheme_id="gobardhan",
        symbol="ADVAIT.NS",
        name="Advait Infratech",
        benchmark_score=81.0,
        score_breakdown=bd,
        contract_value_cr=300.0,
        growth_thesis="Turnkey CBG implementation.",
        ai_reasoning="Internal evaluation: Passed all criteria.",
        public_rationale="EPC partner for bio-energy infrastructure.",
        status="PENDING_ADMIN_APPROVAL",
        proposed_at="2026-10-07T10:00:00Z",
    )
    discovery_store.save_proposal(proposal)

    # Approve as admin (always clean up global GOBARDHAN_CONFIG.watchlist afterwards)
    try:
        approved_stock = discovery_store.approve_proposal("PROP-GOB-ADVAIT-TEST", admin_id="super_admin")
        assert approved_stock is not None
        assert approved_stock.symbol == "ADVAIT.NS"

        # Verify state in database
        updated_prop = discovery_store.get_proposal("PROP-GOB-ADVAIT-TEST")
        assert updated_prop.status == "APPROVED"
        assert updated_prop.resolved_by == "super_admin"

        # Verify stock is now in SchemeRegistry watchlist
        assert scfg.is_company_in_universe("ADVAIT.NS") is True
        assert scfg.get_stock("ADVAIT.NS") is not None
        assert len(scfg.watchlist) == initial_count + 1

        # Verify FastIntelligenceRetriever immediately resolves it
        retriever = FastIntelligenceRetriever()
        comp = retriever.get_company("ADVAIT", scheme_id="gobardhan")
        assert comp is not None
        assert comp.name == "Advait Infratech"
        assert comp.scheme_id == "gobardhan"

        # Verify it appears in get_watchlist
        wl = retriever.get_watchlist(scheme_id="gobardhan")
        symbols_in_wl = [c.symbol for c in wl]
        assert "ADVAIT.NS" in symbols_in_wl
    finally:
        scfg.watchlist[:] = [s for s in scfg.watchlist if s.symbol != "ADVAIT.NS"]


def test_admin_rejection_does_not_add_to_watchlist(discovery_store):
    """Verify rejecting a proposal marks it REJECTED without modifying the watchlist."""
    SchemeRegistry.ensure_defaults()
    scfg = SchemeRegistry.get("gobardhan")
    initial_count = len(scfg.watchlist)

    bd = BenchmarkScoreBreakdown(
        scheme_relevance=15.0, news_coverage=15.0, contract_value=15.0,
        growth_potential=10.0, ai_deterministic=15.0, total_score=70.0,
    )
    proposal = WatchlistProposal(
        proposal_id="PROP-GOB-REJECT-TEST",
        scheme_id="gobardhan",
        symbol="REJECTED.NS",
        name="Rejected Corp",
        benchmark_score=70.0,
        score_breakdown=bd,
        growth_thesis="Not deemed strategic.",
        status="PENDING_ADMIN_APPROVAL",
        proposed_at="2026-10-07T10:00:00Z",
    )
    discovery_store.save_proposal(proposal)

    ok = discovery_store.reject_proposal("PROP-GOB-REJECT-TEST", admin_id="super_admin")
    assert ok is True

    updated_prop = discovery_store.get_proposal("PROP-GOB-REJECT-TEST")
    assert updated_prop.status == "REJECTED"
    assert scfg.is_company_in_universe("REJECTED.NS") is False
    assert len(scfg.watchlist) == initial_count


# ---------------------------------------------------------------------------------
# 5. Telegram Notification & Interactive [YES / NO] Callback (Requirement 5)
# ---------------------------------------------------------------------------------

def test_telegram_notification_card_and_inline_keyboard():
    """Verify Telegram notification message formatting and [YES / NO] inline keyboard markup."""
    bd = BenchmarkScoreBreakdown(
        scheme_relevance=24.0, news_coverage=18.0, contract_value=22.0,
        growth_potential=13.0, ai_deterministic=14.0, total_score=91.0,
    )
    proposal = WatchlistProposal(
        proposal_id="PROP-SAMUDRA-JINDAL-20261007",
        scheme_id="samudra_manthan",
        symbol="JINDCOT.NS",
        name="Jindal Drilling & Industries",
        benchmark_score=91.0,
        score_breakdown=bd,
        contract_value_cr=680.0,
        contract_details=ContractDetails(
            title="ONGC Deepwater Jackup Drilling Charter",
            value_cr=680.0,
            contracting_agency="ONGC",
        ),
        growth_thesis="Secured multi-year offshore jack-up rig charter with ONGC.",
        public_rationale="Key drilling contractor directly benefiting from Samudra Manthan offshore drilling drives.",
        status="PENDING_ADMIN_APPROVAL",
        proposed_at="2026-10-07T10:00:00Z",
    )

    card = render_proposal_admin_card(proposal)
    assert "SCHEME INTEL — WATCHLIST CANDIDATE DISCOVERY" in card
    assert "Jindal Drilling & Industries" in card
    assert "91.0/100" in card
    assert "₹680.0 Cr" in card
    assert "Do you authorize adding `JINDCOT.NS`" in card

    kb = get_proposal_inline_keyboard("PROP-SAMUDRA-JINDAL-20261007")
    buttons = kb["inline_keyboard"][0]
    assert len(buttons) == 2
    assert "YES" in buttons[0]["text"]
    assert buttons[0]["callback_data"] == "proposal:approve:PROP-SAMUDRA-JINDAL-20261007"
    assert "NO" in buttons[1]["text"]
    assert buttons[1]["callback_data"] == "proposal:reject:PROP-SAMUDRA-JINDAL-20261007"


def test_telegram_router_processes_admin_approval_callback(test_db):
    """Verify router accepts callback from admin and rejects unauthorized user."""
    with patch("scheme_intel.delivery.telegram_router.DynamicDiscoveryStore") as mock_store_cls:
        mock_store = MagicMock()
        mock_store_cls.return_value = mock_store

        mock_stock = SchemeStock(
            name="Jindal Drilling",
            symbol="JINDCOT.NS",
            sectors=["Offshore Drilling"],
        )
        mock_prop = MagicMock()
        mock_prop.scheme_id = "samudra_manthan"
        mock_prop.benchmark_score = 91.0
        mock_prop.contract_value_cr = 680.0

        mock_store.approve_proposal.return_value = mock_stock
        mock_store.get_proposal.return_value = mock_prop

        router = TelegramMessageRouter()

        # 1. Non-admin attempt: blocked
        with patch.object(router, "is_admin", return_value=False):
            resp = router.route_message(
                text="proposal:approve:PROP-123",
                user_id="random_user",
                chat_id="chat_123",
            )
            assert "Permission Denied" in resp
            mock_store.approve_proposal.assert_not_called()

        # 2. Admin attempt: approved!
        with patch.object(router, "is_admin", return_value=True):
            resp = router.route_message(
                text="proposal:approve:PROP-123",
                user_id="admin_user",
                chat_id="chat_123",
            )
            assert "APPROVED: ADDED TO WATCHLIST" in resp
            assert "JINDCOT.NS" in resp
            mock_store.approve_proposal.assert_called_once_with("PROP-123", admin_id="admin_user")


# ---------------------------------------------------------------------------------
# 6. Weekly Wednesday Schedule Gating (Requirement 8)
# ---------------------------------------------------------------------------------

def test_wednesday_schedule_rules():
    """Verify engine runs only on Wednesday unless force override is supplied."""
    # Wednesday: 2026-10-07 is Wednesday
    wednesday_dt = datetime(2026, 10, 7, 10, 0, 0, tzinfo=timezone.utc)
    assert is_wednesday_ist(wednesday_dt) is True

    proceed, reason = should_run_discovery(force=False, dt=wednesday_dt)
    assert proceed is True
    assert "Wednesday" in reason

    # Thursday: 2026-10-08 is Thursday
    thursday_dt = datetime(2026, 10, 8, 10, 0, 0, tzinfo=timezone.utc)
    assert is_wednesday_ist(thursday_dt) is False

    proceed_thu, reason_thu = should_run_discovery(force=False, dt=thursday_dt)
    assert proceed_thu is False
    assert "weekly on Wednesdays" in reason_thu

    # Force bypass on Thursday
    proceed_force, reason_force = should_run_discovery(force=True, dt=thursday_dt)
    assert proceed_force is True
    assert "forced" in reason_force


# ---------------------------------------------------------------------------------
# 7. End-to-End Discovery Engine Orchestrator
# ---------------------------------------------------------------------------------

def test_discovery_engine_e2e_run(discovery_store):
    """Verify complete discovery workflow from scraping to proposal creation and notification."""
    SchemeRegistry.ensure_defaults()

    mock_articles = [
        {
            "source": "DGH Tenders Portal",
            "title": "SEAMEC Limited wins ₹380 Cr subsea inspection contract for KG Basin",
            "summary": "SEAMEC awarded major multi-year diving support vessel and underwater inspection contract.",
            "url": "https://dghindia.gov.in/tenders/seamec_kg",
            "tier": 1,
        }
    ]

    mock_notifier = MagicMock()
    mock_notifier.notify_admin_proposal.return_value = True

    engine = SchemeDiscoveryEngine(
        store=discovery_store,
        notifier=mock_notifier,
    )

    report = engine.run_discovery(
        scheme_id="samudra_manthan",
        force=True,
        send_telegram=True,
        custom_web_articles=mock_articles,
    )

    assert report["status"] == "COMPLETED"
    assert report["total_candidates"] >= 1
    assert report["proposals_generated"] >= 1

    # Verify notification was dispatched to admin
    mock_notifier.notify_admin_proposal.assert_called_once()

    # Verify proposal is in database
    prop_record = report["proposals"][0]
    p = discovery_store.get_proposal(prop_record["proposal_id"])
    assert p is not None
    assert p.symbol == "SEAMECLTD.NS"
    assert p.benchmark_score >= 70.0
    assert p.status == "PENDING_ADMIN_APPROVAL"
