"""
Dynamic Discovery Storage and Confidential Audit Store.
Enforces admin vs regular user data access segregation and persists approved stocks.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from pathlib import Path

from .models import (
    WatchlistProposal,
    BenchmarkScoreBreakdown,
    ContractDetails,
    NewsCitation,
    AuditDetailReport,
)
from ..db import SchemeIntelDB
from ..schemes.models import SchemeStock, BeneficiaryRelationshipType, CompanyWatchlistStatus
from ..schemes.registry import SchemeRegistry
from ..logger import get_logger

logger = get_logger(__name__)


class DynamicDiscoveryStore:
    """Manages watchlist proposals, confidential audit logs, and dynamic watchlist stocks."""

    def __init__(self, db: Optional[SchemeIntelDB] = None):
        self.db = db or SchemeIntelDB()

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        """Ensure discovery tables exist."""
        conn.execute("""
        CREATE TABLE IF NOT EXISTS dynamic_watchlist_stocks (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            scheme_id           TEXT NOT NULL,
            symbol              TEXT NOT NULL,
            name                TEXT NOT NULL,
            aliases             TEXT,
            screener_id         TEXT,
            sectors             TEXT,
            relationship_type   TEXT DEFAULT 'BENEFICIARY',
            status              TEXT DEFAULT 'CORE',
            confidence          REAL DEFAULT 1.0,
            rationale           TEXT,
            confidential_reason TEXT,
            contract_value_cr   REAL,
            benchmark_score     REAL,
            proposal_id         TEXT,
            added_at            TEXT NOT NULL,
            added_by            TEXT,
            is_active           INTEGER DEFAULT 1,
            UNIQUE(scheme_id, symbol)
        );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_dynamic_stocks_scheme ON dynamic_watchlist_stocks(scheme_id);")

        conn.execute("""
        CREATE TABLE IF NOT EXISTS scheme_watchlist_proposals (
            id                  TEXT PRIMARY KEY,
            scheme_id           TEXT NOT NULL,
            symbol              TEXT NOT NULL,
            name                TEXT NOT NULL,
            benchmark_score     REAL NOT NULL,
            score_breakdown     TEXT NOT NULL,
            contract_value_cr   REAL,
            contract_details    TEXT,
            growth_thesis       TEXT,
            news_citations      TEXT,
            ai_reasoning        TEXT,
            public_rationale    TEXT,
            status              TEXT NOT NULL DEFAULT 'PENDING_ADMIN_APPROVAL',
            admin_notes         TEXT,
            proposed_at         TEXT NOT NULL,
            resolved_at         TEXT,
            resolved_by         TEXT
        );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_proposals_scheme ON scheme_watchlist_proposals(scheme_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_proposals_status ON scheme_watchlist_proposals(status);")

    def save_proposal(self, proposal: WatchlistProposal) -> str:
        """Persist a candidate proposal."""
        conn = self.db.connect()
        self._ensure_schema(conn)

        score_json = proposal.score_breakdown.model_dump_json() if hasattr(proposal.score_breakdown, "model_dump_json") else json.dumps(proposal.score_breakdown)
        contract_json = proposal.contract_details.model_dump_json() if proposal.contract_details else None
        news_json = json.dumps([n.model_dump() for n in proposal.news_citations])

        conn.execute(
            """
            INSERT OR REPLACE INTO scheme_watchlist_proposals (
                id, scheme_id, symbol, name, benchmark_score, score_breakdown,
                contract_value_cr, contract_details, growth_thesis, news_citations,
                ai_reasoning, public_rationale, status, admin_notes,
                proposed_at, resolved_at, resolved_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                proposal.proposal_id,
                proposal.scheme_id.lower(),
                proposal.symbol.upper(),
                proposal.name,
                proposal.benchmark_score,
                score_json,
                proposal.contract_value_cr,
                contract_json,
                proposal.growth_thesis,
                news_json,
                proposal.ai_reasoning,
                proposal.public_rationale,
                proposal.status,
                proposal.admin_notes,
                proposal.proposed_at,
                proposal.resolved_at,
                proposal.resolved_by,
            ),
        )
        conn.commit()
        logger.info("[DISCOVERY STORE] Saved proposal %s for %s (%s)", proposal.proposal_id, proposal.name, proposal.symbol)
        return proposal.proposal_id

    def get_proposal(self, proposal_id: str) -> Optional[WatchlistProposal]:
        """Fetch proposal by ID."""
        conn = self.db.connect()
        self._ensure_schema(conn)

        row = conn.execute(
            "SELECT * FROM scheme_watchlist_proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        if not row:
            return None

        return self._row_to_proposal(dict(row))

    def list_proposals(
        self,
        scheme_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[WatchlistProposal]:
        """List proposals with optional scheme and status filters."""
        conn = self.db.connect()
        self._ensure_schema(conn)

        query = "SELECT * FROM scheme_watchlist_proposals WHERE 1=1"
        params: List[Any] = []
        if scheme_id:
            query += " AND scheme_id = ?"
            params.append(scheme_id.lower())
        if status:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY proposed_at DESC LIMIT ?"
        params.append(limit)

        rows = conn.execute(query, params).fetchall()
        return [self._row_to_proposal(dict(r)) for r in rows]

    def _row_to_proposal(self, r: Dict[str, Any]) -> WatchlistProposal:
        sb_dict = json.loads(r["score_breakdown"]) if isinstance(r.get("score_breakdown"), str) else (r.get("score_breakdown") or {})
        cd_dict = json.loads(r["contract_details"]) if r.get("contract_details") else None
        news_list = json.loads(r["news_citations"]) if r.get("news_citations") else []

        return WatchlistProposal(
            proposal_id=r["id"],
            scheme_id=r["scheme_id"],
            symbol=r["symbol"],
            name=r["name"],
            benchmark_score=r["benchmark_score"],
            score_breakdown=BenchmarkScoreBreakdown(**sb_dict) if sb_dict else BenchmarkScoreBreakdown(
                scheme_relevance=0, news_coverage=0, contract_value=0, growth_potential=0, ai_deterministic=0, total_score=r["benchmark_score"]
            ),
            contract_value_cr=r.get("contract_value_cr"),
            contract_details=ContractDetails(**cd_dict) if cd_dict else None,
            growth_thesis=r.get("growth_thesis", ""),
            news_citations=[NewsCitation(**n) for n in news_list],
            ai_reasoning=r.get("ai_reasoning", ""),
            public_rationale=r.get("public_rationale", ""),
            status=r.get("status", "PENDING_ADMIN_APPROVAL"),
            admin_notes=r.get("admin_notes"),
            proposed_at=r.get("proposed_at", ""),
            resolved_at=r.get("resolved_at"),
            resolved_by=r.get("resolved_by"),
        )

    def approve_proposal(
        self,
        proposal_id: str,
        admin_id: Optional[str] = None,
        admin_notes: Optional[str] = None,
    ) -> Optional[SchemeStock]:
        """
        Admin approval: updates proposal status, registers stock in dynamic store,
        updates SchemeRegistry watchlist in-memory, and registers company relationship.
        """
        conn = self.db.connect()
        self._ensure_schema(conn)

        proposal = self.get_proposal(proposal_id)
        if not proposal:
            logger.warning("[DISCOVERY STORE] Cannot approve nonexistent proposal: %s", proposal_id)
            return None

        now_utc = datetime.now(timezone.utc).isoformat()

        # 1. Update proposal record
        conn.execute(
            """
            UPDATE scheme_watchlist_proposals
            SET status = 'APPROVED', resolved_at = ?, resolved_by = ?, admin_notes = ?
            WHERE id = ?
            """,
            (now_utc, admin_id or "admin", admin_notes or "Approved by admin", proposal_id),
        )

        # 2. Build SchemeStock
        short_sym = proposal.symbol.split(".")[0]
        aliases = [short_sym, proposal.name]
        sectors = ["Policy Beneficiary"]
        if proposal.scheme_id == "gobardhan":
            sectors = ["Bio-Energy", "CBG / SATAT"]
        elif proposal.scheme_id == "samudra_manthan":
            sectors = ["Offshore Exploration", "Upstream Services"]

        stock = SchemeStock(
            name=proposal.name,
            symbol=proposal.symbol.upper(),
            aliases=aliases,
            screener_id=short_sym,
            sectors=sectors,
            rationale=proposal.public_rationale or proposal.growth_thesis,
            relationship_type=BeneficiaryRelationshipType.BENEFICIARY.value,
            status=CompanyWatchlistStatus.CORE.value,
            confidence=round(proposal.benchmark_score / 100.0, 2),
            evidence=f"Benchmark score {proposal.benchmark_score}/100. Contract: {proposal.contract_value_cr or 'N/A'} Cr.",
            source="Scheme Intel Dynamic Discovery Engine",
            last_verified=now_utc[:10],
        )

        # 3. Insert or update dynamic_watchlist_stocks
        conn.execute(
            """
            INSERT OR REPLACE INTO dynamic_watchlist_stocks (
                scheme_id, symbol, name, aliases, screener_id, sectors,
                relationship_type, status, confidence, rationale,
                confidential_reason, contract_value_cr, benchmark_score,
                proposal_id, added_at, added_by, is_active
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                proposal.scheme_id.lower(),
                stock.symbol,
                stock.name,
                json.dumps(stock.aliases),
                stock.screener_id,
                json.dumps(stock.sectors),
                stock.relationship_type,
                stock.status,
                stock.confidence,
                stock.rationale,
                proposal.ai_reasoning,
                proposal.contract_value_cr,
                proposal.benchmark_score,
                proposal_id,
                now_utc,
                admin_id or "admin",
            ),
        )

        # 4. Record evidence relationship in company_scheme_relationships
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO company_scheme_relationships (
                    company, symbol, scheme_id, relationship_type,
                    evidence, source, source_date, confidence, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stock.name,
                    stock.symbol,
                    proposal.scheme_id.lower(),
                    stock.relationship_type,
                    stock.evidence,
                    "Dynamic Discovery Engine",
                    now_utc[:10],
                    stock.confidence,
                    stock.status,
                ),
            )
        except Exception as e:
            logger.debug("Non-fatal error inserting relationship: %s", e)

        conn.commit()

        # 5. Dynamically inject into SchemeRegistry in memory
        scfg = SchemeRegistry.get(proposal.scheme_id.lower())
        if scfg:
            existing = scfg.get_stock(stock.symbol)
            if not existing:
                scfg.watchlist.append(stock)
                logger.info("[DISCOVERY STORE] Live-injected %s into SchemeRegistry scheme '%s' watchlist.", stock.symbol, proposal.scheme_id)

        logger.info("[DISCOVERY STORE] Approved proposal %s for %s (%s). Added to dynamic watchlist.", proposal_id, stock.name, stock.symbol)
        return stock

    def reject_proposal(
        self,
        proposal_id: str,
        admin_id: Optional[str] = None,
        admin_notes: Optional[str] = None,
    ) -> bool:
        """Admin rejection: sets status to REJECTED."""
        conn = self.db.connect()
        self._ensure_schema(conn)

        now_utc = datetime.now(timezone.utc).isoformat()
        cursor = conn.execute(
            """
            UPDATE scheme_watchlist_proposals
            SET status = 'REJECTED', resolved_at = ?, resolved_by = ?, admin_notes = ?
            WHERE id = ?
            """,
            (now_utc, admin_id or "admin", admin_notes or "Rejected by admin", proposal_id),
        )
        conn.commit()
        success = cursor.rowcount > 0
        if success:
            logger.info("[DISCOVERY STORE] Proposal %s rejected by admin %s", proposal_id, admin_id)
        return success

    def load_approved_stocks(self, scheme_id: Optional[str] = None) -> List[SchemeStock]:
        """Load all active approved stocks from dynamic storage."""
        conn = self.db.connect()
        self._ensure_schema(conn)

        query = "SELECT * FROM dynamic_watchlist_stocks WHERE is_active = 1"
        params: List[Any] = []
        if scheme_id:
            query += " AND scheme_id = ?"
            params.append(scheme_id.lower())

        rows = conn.execute(query, params).fetchall()
        stocks: List[SchemeStock] = []
        for r in rows:
            aliases = json.loads(r["aliases"]) if r.get("aliases") else []
            sectors = json.loads(r["sectors"]) if r.get("sectors") else []
            stocks.append(
                SchemeStock(
                    name=r["name"],
                    symbol=r["symbol"],
                    aliases=aliases,
                    screener_id=r.get("screener_id"),
                    sectors=sectors,
                    rationale=r.get("rationale") or "",
                    relationship_type=r.get("relationship_type") or "BENEFICIARY",
                    status=r.get("status") or "CORE",
                    confidence=r.get("confidence") or 1.0,
                    evidence=f"Benchmark score {r.get('benchmark_score') or 'N/A'}/100",
                    source="Dynamic Discovery Engine",
                    last_verified=r.get("added_at", "")[:10],
                    scheme_id=r.get("scheme_id"),
                )
            )
        return stocks

    def get_confidential_audit(
        self,
        symbol_or_proposal: str,
        is_admin: bool = False,
    ) -> AuditDetailReport:
        """
        Confidential audit view.
        If is_admin is False:
            Only standard public info is returned (reasons, internal score models,
            and confidential AI memos are withheld).
        If is_admin is True:
            Full benchmark breakdown, contract value, citations, and AI reasoning are returned.
        """
        conn = self.db.connect()
        self._ensure_schema(conn)

        clean = symbol_or_proposal.strip().upper()

        # Check dynamic stock table first
        stock_row = conn.execute(
            "SELECT * FROM dynamic_watchlist_stocks WHERE symbol = ? OR screener_id = ? OR proposal_id = ?",
            (clean, clean, symbol_or_proposal),
        ).fetchone()

        # Check proposal table
        prop_rows = conn.execute(
            "SELECT * FROM scheme_watchlist_proposals WHERE symbol = ? OR id = ? ORDER BY proposed_at DESC",
            (clean, symbol_or_proposal),
        ).fetchall()

        proposals = [self._row_to_proposal(dict(pr)) for pr in prop_rows]
        latest_prop = proposals[0] if proposals else None

        if stock_row:
            s_dict = dict(stock_row)
            name = s_dict["name"]
            sym = s_dict["symbol"]
            scheme_id = s_dict["scheme_id"]
            status = "APPROVED_ACTIVE"
            public_rat = s_dict.get("rationale", "")
            bench_score = s_dict.get("benchmark_score")
            contract_val = s_dict.get("contract_value_cr")
            conf_reason = s_dict.get("confidential_reason")
        elif latest_prop:
            name = latest_prop.name
            sym = latest_prop.symbol
            scheme_id = latest_prop.scheme_id
            status = latest_prop.status
            public_rat = latest_prop.public_rationale or latest_prop.growth_thesis
            bench_score = latest_prop.benchmark_score
            contract_val = latest_prop.contract_value_cr
            conf_reason = latest_prop.ai_reasoning
        else:
            # Fallback to SchemeRegistry
            scfg = SchemeRegistry.get_active()
            stk = scfg.get_stock(clean) if scfg else None
            if stk:
                return AuditDetailReport(
                    symbol=stk.symbol,
                    name=stk.name,
                    scheme_id=scfg.id,
                    is_admin_view=is_admin,
                    status="PRE_CONFIGURED_CORE",
                    public_rationale=stk.rationale,
                    benchmark_score=90.0 if is_admin else None,
                    confidential_ai_reasoning="Foundational core component of scheme universe" if is_admin else None,
                    proposals=[],
                )
            return AuditDetailReport(
                symbol=clean,
                name=clean,
                scheme_id="unknown",
                is_admin_view=is_admin,
                status="NOT_FOUND",
                public_rationale="Stock is not in Scheme Intel database.",
            )

        if not is_admin:
            # Mask confidential reasoning and mathematical breakdown for regular users
            return AuditDetailReport(
                symbol=sym,
                name=name,
                scheme_id=scheme_id,
                is_admin_view=False,
                status=status,
                public_rationale=public_rat,
                benchmark_score=None,
                score_breakdown=None,
                contract_value_cr=None,
                contract_details=None,
                confidential_ai_reasoning=None,
                proposals=[],
            )

        # Admin View: Full Unredacted Intelligence File
        score_bd = latest_prop.score_breakdown.model_dump() if (latest_prop and latest_prop.score_breakdown) else None
        c_details = latest_prop.contract_details.model_dump() if (latest_prop and latest_prop.contract_details) else None

        return AuditDetailReport(
            symbol=sym,
            name=name,
            scheme_id=scheme_id,
            is_admin_view=True,
            status=status,
            public_rationale=public_rat,
            benchmark_score=bench_score,
            score_breakdown=score_bd,
            contract_value_cr=contract_val,
            contract_details=c_details,
            confidential_ai_reasoning=conf_reason,
            proposals=[p.model_dump() for p in proposals],
        )
