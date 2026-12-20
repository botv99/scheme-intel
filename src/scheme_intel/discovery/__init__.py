"""
Scheme Intel Dynamic Discovery & Admin Watchlist Engine.
Automated weekly web & ingestion source scanning for scheme-linked contracts,
5-factor quantitative benchmark scoring, confidential audit logging,
and interactive Telegram admin approval workflow.
"""
from __future__ import annotations

from .models import (
    CandidateStock,
    BenchmarkScoreBreakdown,
    ContractDetails,
    NewsCitation,
    WatchlistProposal,
    AuditDetailReport,
)
from .benchmark import SchemeBenchmarkEngine, DEFAULT_BENCHMARK_THRESHOLD
from .store import DynamicDiscoveryStore
from .scanner import SchemeDiscoveryScanner
from .notifier import DiscoveryAdminNotifier, render_proposal_admin_card, get_proposal_inline_keyboard
from .schedule import is_wednesday_ist, should_run_discovery
from .engine import SchemeDiscoveryEngine

__all__ = [
    "CandidateStock",
    "BenchmarkScoreBreakdown",
    "ContractDetails",
    "NewsCitation",
    "WatchlistProposal",
    "AuditDetailReport",
    "SchemeBenchmarkEngine",
    "DEFAULT_BENCHMARK_THRESHOLD",
    "DynamicDiscoveryStore",
    "SchemeDiscoveryScanner",
    "DiscoveryAdminNotifier",
    "render_proposal_admin_card",
    "get_proposal_inline_keyboard",
    "is_wednesday_ist",
    "should_run_discovery",
    "SchemeDiscoveryEngine",
]
