"""
Tests for pharma_cdmo Telegram integration:
- /schemes lists pharma_cdmo alongside gobardhan and samudra_manthan
- /scheme pharma_cdmo renders 8 GREEN & 6 YELLOW grouped by tier with valuation & guidance
- /stock, /why, /what, /when, /setups, /waiting, /research work for all 14 pharma_cdmo symbols
  with strict isolation (no leakage into gobardhan or samudra_manthan)
- Fast YAML commands: /moat SYMBOL, /timeline, /blockers
"""
from __future__ import annotations

from unittest.mock import MagicMock

from scheme_intel.delivery.telegram_router import TelegramMessageRouter
from scheme_intel.delivery.request_store import RequestStore
from scheme_intel.intelligence_memory.builder import IntelligenceSnapshotBuilder
from scheme_intel.intelligence_memory.store import IntelligenceStore
from datetime import datetime, timezone
from scheme_intel.intelligence_memory.models import (
    IntelligenceSnapshot,
    SchemeIntelligence,
    CompanyIntelligence,
    SnapshotHealthStatus,
)
from scheme_intel.intelligence_memory.retrieval import FastIntelligenceRetriever
from scheme_intel.intelligence_memory.resolver import IntentResolver, IntentType
from scheme_intel.licensing.session import SessionStore
from scheme_intel.research.queue import ResearchQueue
from scheme_intel.schemes.registry import SchemeRegistry
from scheme_intel.schemes.pharma_cdmo.memory import load_pharma_cdmo_memory


class _MultiSchemeTestRetriever(FastIntelligenceRetriever):
    def __init__(self, snapshots):
        super().__init__(auto_build_if_missing=False)
        self._snaps = snapshots

    def get_status(self, force_reload: bool = False, scheme_id=None):
        sid = (scheme_id or "gobardhan").strip().lower()
        snap = self._snaps.get(sid)
        if not snap:
            return SnapshotHealthStatus.MISSING, None, f"No snapshot for {sid}"
        return SnapshotHealthStatus.READY, snap, "READY"


def _build_fast_snapshot(sid: str) -> IntelligenceSnapshot:
    now = datetime.now(timezone.utc).isoformat()
    scfg = SchemeRegistry.get(sid)
    companies = {}
    for st in scfg.watchlist:
        sym = st.symbol.upper()
        companies[sym] = CompanyIntelligence(
            symbol=sym,
            short_symbol=sym.split(".")[0],
            name=st.name,
            scheme_id=sid,
            scheme_name=scfg.name,
            sectors=list(st.sectors),
            status="WAIT",
            price=1000.0,
            catalyst=f"{sid} catalyst",
        )
    return IntelligenceSnapshot(
        snapshot_id=f"SNAP-TEST-{sid}",
        generated_at=now,
        scheme_id=sid,
        scheme_ids=[sid],
        total_companies_monitored=len(companies),
        schemes={
            sid: SchemeIntelligence(
                scheme_id=sid,
                name=scfg.name,
                description=scfg.description,
                watchlist_count=len(companies),
                last_update=now,
            )
        },
        companies=companies,
    )


def _make_router(tmp_path):
    snaps = {sid: _build_fast_snapshot(sid) for sid in ("gobardhan", "samudra_manthan", "pharma_cdmo")}
    retriever = _MultiSchemeTestRetriever(snaps)
    entitlement = MagicMock()
    entitlement.get_licensed_schemes.return_value = ["gobardhan", "samudra_manthan", "pharma_cdmo"]
    entitlement.authorize_access.return_value = (True, "OK")
    entitlement.resolve_customer.return_value = "cust-test"

    router = TelegramMessageRouter(
        retriever=retriever,
        research_queue=ResearchQueue(db_path=tmp_path / "research.db"),
        request_store=RequestStore(db_path=tmp_path / "req.db"),
        session_store=SessionStore(db_path=tmp_path / "sess.db"),
        entitlement_service=entitlement,
    )
    return router


def test_schemes_lists_all_three_and_scheme_overview_groups_tiers(tmp_path):
    router = _make_router(tmp_path)

    resp_schemes = router.route_message("/schemes", user_id="u1", chat_id="c1")
    assert "gobardhan" in resp_schemes.lower()
    assert "samudra_manthan" in resp_schemes.lower() or "samudra manthan" in resp_schemes.lower()
    assert "pharma_cdmo" in resp_schemes.lower() or "pharma cdmo" in resp_schemes.lower()

    resp_overview = router.route_message("/scheme pharma_cdmo", user_id="u1", chat_id="c1")
    assert "GREEN — Concentrate (8)" in resp_overview
    assert "YELLOW — Watch (6)" in resp_overview
    assert "ANTHEM" in resp_overview and "~94.1" in resp_overview
    assert "SENORES" in resp_overview and "30-40% (1yr)" in resp_overview


def test_existing_commands_and_strict_scheme_isolation(tmp_path):
    router = _make_router(tmp_path)
    mem = load_pharma_cdmo_memory()
    # Switch active session to pharma_cdmo
    router.session_store.set_active_scheme("u1", "pharma_cdmo")

    for stock in mem["stocks"]:
        ticker = stock["nse_ticker"]
        r_stock = router.route_message(f"/stock {ticker}", user_id="u1", chat_id="c1")
        assert ticker in r_stock or stock["name"] in r_stock

    for cmd in ("/why BLUEJET", "/what BLUEJET", "/when BLUEJET", "/setups", "/waiting"):
        resp = router.route_message(cmd, user_id="u1", chat_id="c1")
        assert isinstance(resp, str) and len(resp) > 0

    # /research resolves to RESEARCH_REQUEST scoped to pharma_cdmo
    intent_res = IntentResolver.resolve("/research BIOSECURE impact on pharma_cdmo", active_scheme="pharma_cdmo")
    assert intent_res.intent_type == IntentType.RESEARCH_REQUEST
    assert intent_res.scheme_id == "pharma_cdmo"

    # Strict isolation: pharma_cdmo ticker must NOT leak into gobardhan or samudra_manthan
    router.session_store.set_active_scheme("u2", "gobardhan")
    leak_gob = router.route_message("/stock BLUEJET", user_id="u2", chat_id="c2")
    assert "not found" in leak_gob.lower() or "not in" in leak_gob.lower() or "unknown" in leak_gob.lower()

    router.session_store.set_active_scheme("u3", "samudra_manthan")
    leak_sam = router.route_message("/stock DIVISLAB", user_id="u3", chat_id="c3")
    assert "not found" in leak_sam.lower() or "not in" in leak_sam.lower() or "unknown" in leak_sam.lower()


def test_three_new_fast_commands_moat_timeline_blockers(tmp_path):
    router = _make_router(tmp_path)

    moat_blue = router.route_message("/moat BLUEJET", user_id="u1", chat_id="c1")
    assert "BLUEJET" in moat_blue
    assert "GREEN" in moat_blue
    assert "~32.7" in moat_blue
    assert "26.1%" in moat_blue
    assert "GE Healthcare" in moat_blue

    moat_senores = router.route_message("/moat SENORES", user_id="u1", chat_id="c1")
    assert "YELLOW" in moat_senores
    assert "Yellow Blocker:" in moat_senores
    assert "Debtor days (187)" in moat_senores

    timeline = router.route_message("/timeline", user_id="u1", chat_id="c1")
    assert "PHARMA CDMO CATALYST TIMELINE" in timeline
    assert "2027-01" in timeline
    assert "2027-02" in timeline

    blockers = router.route_message("/blockers", user_id="u1", chat_id="c1")
    assert "YELLOW WATCH UPGRADE BLOCKERS (6)" in blockers
    for t in ("SYNGENE", "NAVINFLUOR", "SENORES", "GLAND", "WINDLAS", "AKUMS"):
        assert t in blockers
