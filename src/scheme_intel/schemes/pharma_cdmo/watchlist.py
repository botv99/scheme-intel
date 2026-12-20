"""
Pharma CDMO, CRDMO & CMO Watchlist.
Built directly from config/memory/pharma_cdmo_memory.yaml (8 GREEN, 6 YELLOW active; 7 ORANGE excluded).
"""
from __future__ import annotations

from typing import Dict, List

from ..models import (
    BeneficiaryRelationshipType,
    CompanyWatchlistStatus,
    SchemeStock,
)
from .memory import load_pharma_cdmo_memory

_TIER_TO_STATUS = {
    "GREEN": CompanyWatchlistStatus.CORE.value,
    "YELLOW": CompanyWatchlistStatus.WATCH.value,
    "ORANGE": CompanyWatchlistStatus.EXCLUDED.value,
}


def _build_watchlist() -> List[SchemeStock]:
    memory = load_pharma_cdmo_memory()
    stocks: List[SchemeStock] = []
    for item in memory.get("stocks", []):
        tier = str(item.get("tier", "WATCH")).upper()
        segment = str(item.get("segment", "CDMO"))
        rationale_parts = [
            f"[{tier} | {segment}]",
            f"ROCE {item.get('roce_pct')}%",
            f"PE {item.get('ttm_pe_note') or item.get('ttm_pe')} ({item.get('valuation')})",
            f"Guidance: {item.get('guidance')}",
            f"Niches: {item.get('niches_score')} ({item.get('niches_detail')})",
            f"KSM Risk: {item.get('ksm_risk')}",
        ]
        if item.get("upgrade_blocker"):
            rationale_parts.append(f"Upgrade Blocker: {item['upgrade_blocker']}")

        stocks.append(
            SchemeStock(
                name=str(item["name"]),
                symbol=str(item["symbol"]),
                aliases=list(item.get("aliases", [])),
                screener_id=str(item.get("screener_id") or item["symbol"].split(".")[0]),
                sectors=["Pharma", segment, "CDMO / Specialty"],
                rationale=" | ".join(rationale_parts),
                relationship_type=BeneficiaryRelationshipType.BENEFICIARY.value,
                status=_TIER_TO_STATUS.get(tier, CompanyWatchlistStatus.WATCH.value),
                confidence=1.0 if tier == "GREEN" else 0.75,
                evidence=str(item.get("regulatory_status", "")),
                source="config/memory/pharma_cdmo_memory.yaml",
                last_verified=str(memory.get("last_updated", "2026-12-20")),
                scheme_id="pharma_cdmo",
            )
        )
    return stocks


def _build_excluded_orange() -> List[Dict[str, object]]:
    memory = load_pharma_cdmo_memory()
    return list(memory.get("excluded_orange_watchlist", []))


PHARMA_CDMO_WATCHLIST: List[SchemeStock] = _build_watchlist()
EXCLUDED_ORANGE_WATCHLIST: List[Dict[str, object]] = _build_excluded_orange()
WATCHLIST = PHARMA_CDMO_WATCHLIST
