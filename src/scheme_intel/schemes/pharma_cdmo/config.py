"""
Pharma CDMO, CRDMO & CMO Scheme Configuration Object.
"""
from __future__ import annotations

from ..models import SchemeConfig
from .memory import load_pharma_cdmo_memory
from .watchlist import PHARMA_CDMO_WATCHLIST, EXCLUDED_ORANGE_WATCHLIST
from .sources import PHARMA_CDMO_SOURCES
from .mapping import (
    PHARMA_CDMO_KEYWORDS,
    PHARMA_CDMO_ENTITIES,
    PHARMA_CDMO_COMPANY_MAPPINGS,
    PHARMA_CDMO_EVENT_TAXONOMY,
)

PHARMA_CDMO_STRUCTURED_KNOWLEDGE = load_pharma_cdmo_memory()

PHARMA_CDMO_RULES = {
    "tiers": {
        "GREEN": "Concentrate",
        "YELLOW": "Watch (requires upgrade_blocker clearance)",
        "ORANGE": "Excluded (reject from setups)",
    },
    "excluded_orange_watchlist": [entry["name"] for entry in EXCLUDED_ORANGE_WATCHLIST],
    "reject_excluded_from_setups": True,
    "yellow_requires_upgrade_blocker": True,
}

PHARMA_CDMO_CONFIG = SchemeConfig(
    id="pharma_cdmo",
    name="Pharma CDMO, CRDMO & CMO",
    enabled=True,
    description=(
        "Isolated scheme tracking Indian Pharma CDMO, CRDMO, and CMO companies "
        "(8 GREEN active, 6 YELLOW watch, 7 ORANGE excluded) alongside regulatory, "
        "capex, trade-deal, and BIOSECURE catalysts."
    ),
    focus="Pharma CDMO / CRDMO / CMO / China+1 / BIOSECURE",
    ministries=[
        "Department of Pharmaceuticals (DoP / MoCF)",
        "Ministry of Commerce & Industry (Trade Deals)",
        "Central Drugs Standard Control Organisation (CDSCO)",
    ],
    sources=PHARMA_CDMO_SOURCES,
    watchlist=PHARMA_CDMO_WATCHLIST,
    keywords=PHARMA_CDMO_KEYWORDS,
    entities=PHARMA_CDMO_ENTITIES,
    industries=[
        "Pharmaceuticals",
        "CDMO",
        "CRDMO",
        "CMO",
        "Specialty Chemicals & Intermediates",
        "Biologics & Peptides",
    ],
    company_mappings=PHARMA_CDMO_COMPANY_MAPPINGS,
    event_taxonomy=PHARMA_CDMO_EVENT_TAXONOMY,
    structured_knowledge=PHARMA_CDMO_STRUCTURED_KNOWLEDGE,
    rules=PHARMA_CDMO_RULES,
)
