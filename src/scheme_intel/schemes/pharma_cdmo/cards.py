"""
Fast, zero-latency Telegram card renderers for pharma_cdmo backed strictly by
config/memory/pharma_cdmo_memory.yaml (no live scraping or LLM calls).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional

from .memory import (
    load_pharma_cdmo_memory,
    get_stocks_by_tier,
    get_excluded_orange_watchlist,
)
from .ai_context import get_upcoming_60d_timeline_events


def _find_stock(symbol_or_name: str, memory: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    raw = (symbol_or_name or "").strip().lower()
    ticker = raw.split(".")[0].upper()
    for s in memory.get("stocks", []):
        if str(s.get("nse_ticker", "")).upper() == ticker:
            return s
        if str(s.get("symbol", "")).upper().split(".")[0] == ticker:
            return s
        if str(s.get("name", "")).strip().lower() == raw:
            return s
        if any(str(a).strip().lower() == raw for a in s.get("aliases", [])):
            return s
    return None


def _fmt_pe(stock: Dict[str, Any]) -> str:
    note = stock.get("ttm_pe_note") or stock.get("ttm_pe") or "N/A"
    val = stock.get("valuation", "")
    return f"{note} ({val})" if val else str(note)


def render_pharma_cdmo_scheme_overview(is_stale: bool = False, memory: Optional[Dict[str, Any]] = None) -> str:
    """Render `/scheme pharma_cdmo` with 8 GREEN (Concentrate) and 6 YELLOW (Watch) grouped by tier."""
    mem = memory if memory is not None else load_pharma_cdmo_memory()
    green = get_stocks_by_tier("GREEN", mem)
    yellow = get_stocks_by_tier("YELLOW", mem)
    orange_count = len(get_excluded_orange_watchlist(mem))
    stale_banner = "⚠️ _Snapshot marked stale — showing cached YAML memory_\n\n" if is_stale else ""

    lines = [
        f"{stale_banner}🏛️ *PHARMA CDMO, CRDMO & CMO* (`pharma_cdmo`)",
        f"Active Universe: {len(green) + len(yellow)} stocks ({len(green)} GREEN, {len(yellow)} YELLOW) | Excluded ORANGE: {orange_count}",
        "",
        f"🟢 *GREEN — Concentrate ({len(green)})*",
    ]
    for s in green:
        lines.append(f"• *{s['nse_ticker']}* ({s['segment']}) — PE {_fmt_pe(s)} | Guid: {s['guidance']}")

    lines.extend(["", f"🟡 *YELLOW — Watch ({len(yellow)})*"])
    for s in yellow:
        lines.append(f"• *{s['nse_ticker']}* ({s['segment']}) — PE {_fmt_pe(s)} | Guid: {s['guidance']}")

    lines.extend([
        "",
        "Fast commands: `/moat SYMBOL` | `/timeline` | `/blockers`",
    ])
    return "\n".join(lines)


def render_moat_card(symbol_or_name: str, memory: Optional[Dict[str, Any]] = None) -> str:
    """Render instant compact `/moat SYMBOL` card from pharma_cdmo_memory.yaml."""
    mem = memory if memory is not None else load_pharma_cdmo_memory()
    clean = (symbol_or_name or "").strip()
    if not clean:
        return "Usage: `/moat <SYMBOL>` (e.g. `/moat BLUEJET`, `/moat DIVISLAB`, `/moat SENORES`)."

    stock = _find_stock(clean, mem)
    if not stock:
        for ex in get_excluded_orange_watchlist(mem):
            if str(ex.get("name", "")).strip().lower() == clean.lower():
                return (
                    f"🟠 *{ex['name']}* — EXCLUDED (ORANGE tier)\n"
                    f"Reason: {ex.get('reason', 'Rejected from active setups.')}"
                )
        return f"Symbol `{clean}` not found in `pharma_cdmo` memory. Use `/scheme pharma_cdmo` to view the 14 active stocks."

    tier = str(stock.get("tier", "")).upper()
    icon = "🟢" if tier == "GREEN" else "🟡"
    risks = "; ".join(str(r) for r in stock.get("risks", [])) or "None flagged"
    lines = [
        f"{icon} *{stock['nse_ticker']} — {stock['name']}* ({stock['segment']})",
        f"*Tier:* {tier} ({stock['action']})",
        f"*P/E:* {_fmt_pe(stock)} | *ROCE:* {stock.get('roce_pct', 'N/A')}% | *Guidance:* {stock.get('guidance', 'N/A')}",
        f"*Niches:* {stock.get('niches_score', 'N/A')} ({stock.get('niches_detail', 'N/A')})",
        f"*USFDA / Reg:* {stock.get('regulatory_status', 'N/A')}",
        f"*KSM Risk:* {stock.get('ksm_risk', 'N/A')}",
        f"*Concentration / Key Risks:* {risks}",
    ]
    if tier == "YELLOW" and stock.get("upgrade_blocker"):
        lines.append(f"*Yellow Blocker:* {stock['upgrade_blocker']}")
    return "\n".join(lines)


def render_timeline_card(
    reference_date: Optional[date | datetime | str] = None,
    memory: Optional[Dict[str, Any]] = None,
) -> str:
    """Render `/timeline` showing current month + next 2 months of scheduled pharma_cdmo catalysts."""
    mem = memory if memory is not None else load_pharma_cdmo_memory()
    events = get_upcoming_60d_timeline_events(reference_date=reference_date, memory=mem)
    lines = [
        "📅 *PHARMA CDMO CATALYST TIMELINE (Current + Next 2 Months)*",
        "",
    ]
    if not events:
        lines.append("No scheduled catalysts found in this window.")
        return "\n".join(lines)

    current_month = None
    for ev in events:
        m = ev["month"]
        if m != current_month:
            if current_month is not None:
                lines.append("")
            q = f" ({ev['fiscal_quarter']})" if ev.get("fiscal_quarter") else ""
            lines.append(f"*{m}{q}*")
            current_month = m
        lines.append(f"• {ev['event']}")
    return "\n".join(lines)


def render_blockers_card(memory: Optional[Dict[str, Any]] = None) -> str:
    """Render `/blockers` listing all 6 Yellow Watch stocks and their single upgrade condition."""
    mem = memory if memory is not None else load_pharma_cdmo_memory()
    yellow = get_stocks_by_tier("YELLOW", mem)
    lines = [
        f"🟡 *PHARMA CDMO — YELLOW WATCH UPGRADE BLOCKERS ({len(yellow)})*",
        "",
    ]
    for s in yellow:
        lines.append(f"• *{s['nse_ticker']}* ({s['name']}): {s.get('upgrade_blocker', 'Pending confirmation')}")
    return "\n".join(lines)
