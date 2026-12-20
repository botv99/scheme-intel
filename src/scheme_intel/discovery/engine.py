"""
Scheme Intel Discovery Engine Orchestrator.
Executes the full pipeline:
Ingestion Scraping -> Entity & Contract Extraction -> 5-Factor Benchmark Scoring -> Admin Proposals & Telegram Dispatch.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .models import CandidateStock, WatchlistProposal
from .scanner import SchemeDiscoveryScanner
from .benchmark import SchemeBenchmarkEngine
from .store import DynamicDiscoveryStore
from .notifier import DiscoveryAdminNotifier
from .schedule import should_run_discovery
from ..schemes.registry import SchemeRegistry
from ..schemes.models import SchemeConfig
from ..logger import get_logger

logger = get_logger(__name__)


class SchemeDiscoveryEngine:
    """Orchestrates weekly scheme stock discovery, benchmarking, and admin approvals."""

    def __init__(
        self,
        scanner: Optional[SchemeDiscoveryScanner] = None,
        benchmark: Optional[SchemeBenchmarkEngine] = None,
        store: Optional[DynamicDiscoveryStore] = None,
        notifier: Optional[DiscoveryAdminNotifier] = None,
    ):
        self.scanner = scanner or SchemeDiscoveryScanner()
        self.benchmark = benchmark or SchemeBenchmarkEngine()
        self.store = store or DynamicDiscoveryStore()
        self.notifier = notifier or DiscoveryAdminNotifier()

    def run_discovery(
        self,
        scheme_id: Optional[str] = None,
        force: bool = False,
        send_telegram: bool = True,
        custom_web_articles: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Execute discovery run.
        Args:
            scheme_id: Specific scheme to search, or None for all active schemes.
            force: If True, bypass Wednesday check.
            send_telegram: Whether to send interactive approval requests to admin.
            custom_web_articles: Optional mock or live web articles for scanning.
        """
        proceed, schedule_reason = should_run_discovery(force=force)
        if not proceed:
            logger.info("[DISCOVERY ENGINE] %s", schedule_reason)
            return {
                "status": "SKIPPED",
                "reason": schedule_reason,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "proposals_generated": 0,
                "candidates_evaluated": 0,
            }

        # Resolve target schemes
        SchemeRegistry.ensure_defaults()
        if scheme_id:
            cfg = SchemeRegistry.get(scheme_id)
            target_schemes = [cfg] if cfg else []
        else:
            target_schemes = SchemeRegistry.get_active_schemes()

        if not target_schemes:
            logger.warning("[DISCOVERY ENGINE] No registered schemes found to scan.")
            return {
                "status": "NO_SCHEMES",
                "proposals_generated": 0,
                "candidates_evaluated": 0,
            }

        report: Dict[str, Any] = {
            "status": "COMPLETED",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "schemes_scanned": [s.id for s in target_schemes],
            "total_candidates": 0,
            "proposals_generated": 0,
            "proposals": [],
        }

        for scheme in target_schemes:
            sid = scheme.id.lower()
            logger.info("[DISCOVERY ENGINE] Scanning sources for scheme '%s' (%s)...", scheme.name, sid)

            candidates = self.scanner.scan_for_scheme(sid, custom_web_articles=custom_web_articles)
            report["total_candidates"] += len(candidates)

            for cand in candidates:
                passed, score_breakdown = self.benchmark.evaluate(cand)
                cand.benchmark_score = score_breakdown

                if passed:
                    now_utc = datetime.now(timezone.utc).isoformat()
                    date_tag = now_utc[:10].replace("-", "")
                    clean_sym = cand.symbol.replace(".", "_")
                    prop_id = f"PROP-{sid.upper()}-{clean_sym}-{date_tag}"

                    # Formulate confidential AI reasoning and safe public rationale
                    c_val = cand.contract.value_cr if cand.contract else None
                    confidential_reasoning = (
                        f"Algorithmic Benchmark: {score_breakdown.total_score}/100. "
                        f"Relevance: {score_breakdown.scheme_relevance}/25. "
                        f"Contract: {score_breakdown.contract_value}/25 ({c_val or 'Undisclosed'} Cr). "
                        f"News: {score_breakdown.news_coverage}/20. "
                        f"Growth: {score_breakdown.growth_potential}/15. "
                        f"AI Deterministic: {score_breakdown.ai_deterministic}/15. "
                        f"Verified alignment: {score_breakdown.ai_notes}."
                    )
                    public_rationale = (
                        f"Identified as significant commercial beneficiary of {scheme.name} "
                        f"with active contract/tender exposure and strong policy tailwinds."
                    )

                    proposal = WatchlistProposal(
                        proposal_id=prop_id,
                        scheme_id=sid,
                        symbol=cand.symbol,
                        name=cand.name,
                        benchmark_score=score_breakdown.total_score,
                        score_breakdown=score_breakdown,
                        contract_value_cr=c_val,
                        contract_details=cand.contract,
                        growth_thesis=cand.growth_thesis,
                        news_citations=cand.news,
                        ai_reasoning=confidential_reasoning,
                        public_rationale=public_rationale,
                        status="PENDING_ADMIN_APPROVAL",
                        proposed_at=now_utc,
                    )

                    # Persist to database
                    self.store.save_proposal(proposal)
                    report["proposals_generated"] += 1
                    report["proposals"].append({
                        "proposal_id": prop_id,
                        "scheme_id": sid,
                        "symbol": cand.symbol,
                        "name": cand.name,
                        "benchmark_score": score_breakdown.total_score,
                    })

                    # Dispatch interactive Telegram alert to admin
                    if send_telegram:
                        self.notifier.notify_admin_proposal(proposal)

        return report
