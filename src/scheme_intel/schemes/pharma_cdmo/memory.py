"""
Lightweight YAML memory loader for the Pharma CDMO, CRDMO & CMO scheme.
Reads config/memory/pharma_cdmo_memory.yaml cleanly with zero external side effects.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_MEMORY_PATH = REPO_ROOT / "config" / "memory" / "pharma_cdmo_memory.yaml"


def load_pharma_cdmo_memory(path: Optional[Path | str] = None) -> Dict[str, Any]:
    """Load and return the parsed pharma_cdmo memory YAML dictionary."""
    target = Path(path) if path is not None else DEFAULT_MEMORY_PATH
    with target.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in pharma_cdmo memory YAML, got {type(data).__name__}")
    return data


def get_stocks_by_tier(tier: str, memory: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Return active stocks filtered by tier ('GREEN' or 'YELLOW')."""
    data = memory if memory is not None else load_pharma_cdmo_memory()
    target_tier = tier.strip().upper()
    return [s for s in data.get("stocks", []) if str(s.get("tier", "")).upper() == target_tier]


def get_excluded_orange_watchlist(memory: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Return excluded ORANGE-tier stocks rejected from active trade setups."""
    data = memory if memory is not None else load_pharma_cdmo_memory()
    return list(data.get("excluded_orange_watchlist", []))


def is_excluded_orange(name_or_symbol: str, memory: Optional[Dict[str, Any]] = None) -> bool:
    """Return True if a company name matches the excluded ORANGE watchlist."""
    clean = (name_or_symbol or "").strip().lower()
    if not clean:
        return False
    for entry in get_excluded_orange_watchlist(memory):
        if str(entry.get("name", "")).strip().lower() == clean:
            return True
    return False


def get_yellow_upgrade_blockers(memory: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Return {symbol: upgrade_blocker} mapping for all YELLOW-tier watch stocks."""
    return {
        str(s["symbol"]): str(s["upgrade_blocker"])
        for s in get_stocks_by_tier("YELLOW", memory)
        if s.get("symbol") and s.get("upgrade_blocker")
    }


def get_timeline_for_month(month: str, memory: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Return the timeline_events entry for a YYYY-MM month key, if present."""
    data = memory if memory is not None else load_pharma_cdmo_memory()
    target = (month or "").strip()
    for entry in data.get("timeline_events", []):
        if str(entry.get("month", "")).strip() == target:
            return entry
    return None


def get_active_timeline_events(
    reference_date: Optional[datetime] = None,
    memory: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    Return scheduled timeline_events for the current month and next month so they
    can be injected into the pharma_cdmo IntelligenceSnapshot without going stale.
    """
    data = memory if memory is not None else load_pharma_cdmo_memory()
    now = reference_date if reference_date is not None else datetime.now(timezone.utc)
    curr_month = f"{now.year:04d}-{now.month:02d}"
    next_year = now.year + (1 if now.month == 12 else 0)
    next_month_num = 1 if now.month == 12 else now.month + 1
    next_month = f"{next_year:04d}-{next_month_num:02d}"

    target_months = (curr_month, next_month)
    active: List[Dict[str, Any]] = []
    for entry in data.get("timeline_events", []):
        m = str(entry.get("month", "")).strip()
        if m in target_months:
            for ev_text in entry.get("events", []):
                active.append({
                    "scheme_id": "pharma_cdmo",
                    "month": m,
                    "period": entry.get("period", m),
                    "fiscal_quarter": entry.get("fiscal_quarter", ""),
                    "event": ev_text,
                    "scheduled": True,
                    "persistent": True,
                    "category": "SCHEDULED_TIMELINE_CATALYST",
                })
    return active
