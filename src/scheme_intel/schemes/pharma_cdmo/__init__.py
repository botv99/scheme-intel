"""
Pharma CDMO, CRDMO & CMO Scheme Package (Data & Memory Layer).
"""
from __future__ import annotations

from .config import (
    PHARMA_CDMO_CONFIG,
    PHARMA_CDMO_STRUCTURED_KNOWLEDGE,
    PHARMA_CDMO_RULES,
)
from .watchlist import (
    PHARMA_CDMO_WATCHLIST,
    EXCLUDED_ORANGE_WATCHLIST,
    WATCHLIST,
)
from .sources import PHARMA_CDMO_SOURCES, SOURCES
from .mapping import (
    PHARMA_CDMO_KEYWORDS,
    PHARMA_CDMO_ENTITIES,
    PHARMA_CDMO_COMPANY_MAPPINGS,
    PHARMA_CDMO_EVENT_TAXONOMY,
    COMPANY_KEYWORDS,
)
from .memory import (
    load_pharma_cdmo_memory,
    get_stocks_by_tier,
    get_excluded_orange_watchlist,
    is_excluded_orange,
    get_yellow_upgrade_blockers,
    get_timeline_for_month,
    get_active_timeline_events,
)
from .safety_gate import cdmo_setup_safety_gate, is_in_results_window
from .ai_context import (
    FACT_AGENT_GROUNDING_INSTRUCTION,
    PHARMA_CDMO_BEAR_PROMPT_EXTENSION,
    PHARMA_CDMO_ARBITER_PROMPT_EXTENSION,
    get_upcoming_60d_timeline_events,
    build_pharma_cdmo_memory_context,
    build_pharma_cdmo_dual_horizon_fallback,
    build_pharma_cdmo_fallback_card,
    build_pharma_cdmo_agent_prompts,
)
from .cards import (
    render_pharma_cdmo_scheme_overview,
    render_moat_card,
    render_timeline_card,
    render_blockers_card,
)

__all__ = [
    "PHARMA_CDMO_CONFIG",
    "PHARMA_CDMO_STRUCTURED_KNOWLEDGE",
    "PHARMA_CDMO_RULES",
    "PHARMA_CDMO_WATCHLIST",
    "EXCLUDED_ORANGE_WATCHLIST",
    "WATCHLIST",
    "PHARMA_CDMO_SOURCES",
    "SOURCES",
    "PHARMA_CDMO_KEYWORDS",
    "PHARMA_CDMO_ENTITIES",
    "PHARMA_CDMO_COMPANY_MAPPINGS",
    "PHARMA_CDMO_EVENT_TAXONOMY",
    "COMPANY_KEYWORDS",
    "load_pharma_cdmo_memory",
    "get_stocks_by_tier",
    "get_excluded_orange_watchlist",
    "is_excluded_orange",
    "get_yellow_upgrade_blockers",
    "get_timeline_for_month",
    "get_active_timeline_events",
    "cdmo_setup_safety_gate",
    "is_in_results_window",
    "FACT_AGENT_GROUNDING_INSTRUCTION",
    "PHARMA_CDMO_BEAR_PROMPT_EXTENSION",
    "PHARMA_CDMO_ARBITER_PROMPT_EXTENSION",
    "get_upcoming_60d_timeline_events",
    "build_pharma_cdmo_memory_context",
    "build_pharma_cdmo_dual_horizon_fallback",
    "build_pharma_cdmo_fallback_card",
    "build_pharma_cdmo_agent_prompts",
    "render_pharma_cdmo_scheme_overview",
    "render_moat_card",
    "render_timeline_card",
    "render_blockers_card",
]
