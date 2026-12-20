"""
Isolated AI Research & Multi-Agent Synthesis Context for pharma_cdmo.
Strictly scoped to scheme == 'pharma_cdmo'; zero changes to AI providers,
HTTP 429 cooldown logic, fallback behavior, or gobardhan/samudra_manthan prompts.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from ...reliability import resolve_active_catalysts
from .memory import load_pharma_cdmo_memory

FACT_AGENT_GROUNDING_INSTRUCTION = (
    "Never hallucinate valuations, FDA status, or guidance—cite the injected memory snapshot "
    "and tag live news separately."
)

PHARMA_CDMO_BEAR_PROMPT_EXTENSION = """
PHARMA CDMO STRESS-TEST MANDATE (scheme == 'pharma_cdmo'):
Explicitly stress-test and quantify all 4 pharma-specific failure modes:
1. Valuation vs. growth guidance: Flag P/E > 70x execution risk and any mismatch between TTM P/E and 1yr/multi-year guidance.
2. USFDA / Cenexi / regulatory overhang: Check active Warning Letters, OAI, Form 483 (data integrity vs procedural), or European site turnaround risk (e.g., Cenexi).
3. Client concentration & Chinese KSM dependency: Flag single-customer concentration (e.g., GE Healthcare, Fermion), CMS shipment lumpiness, and API/KSM import exposure.
4. Commissioning depreciation drag & working capital: Flag near-term margin drag from new unit startups/commissioning and elevated debtor days / working-capital strain.
"""

PHARMA_CDMO_ARBITER_PROMPT_EXTENSION = """
PHARMA CDMO DUAL-HORIZON VERDICT MANDATE (scheme == 'pharma_cdmo'):
Do NOT emit a single flat BULL/BEAR/MIXED label. Instead, ALWAYS output these two explicit horizon lines:
SWING HORIZON (2-8 weeks): [BULL / BEAR / WAIT — reason, e.g., pre-earnings or commissioning drag]
COMPOUNDER HORIZON (5-15 years): [ACCUMULATE ON DIPS / HOLD / WATCHLIST — reason]
"""


def _normalize_ticker(symbol: str) -> str:
    return (symbol or "").strip().upper().split(".")[0]


def _coerce_date(value: Optional[date | datetime | str]) -> date:
    if value is None:
        return datetime.now(timezone.utc).date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return date.fromisoformat(text[:10])


def _find_stock_entry(symbol: str, memory: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    norm = _normalize_ticker(symbol)
    low = (symbol or "").strip().lower()
    for stock in memory.get("stocks", []):
        if _normalize_ticker(str(stock.get("symbol", ""))) == norm:
            return stock
        if low == str(stock.get("name", "")).strip().lower():
            return stock
        if any(low == str(a).strip().lower() for a in stock.get("aliases", [])):
            return stock
    return None


def _month_key(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def get_upcoming_60d_timeline_events(
    reference_date: Optional[date | datetime | str] = None,
    memory: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Return scheduled pharma_cdmo timeline_events across the upcoming 60-day window (current + next 2 months)."""
    mem = memory if memory is not None else load_pharma_cdmo_memory()
    current = _coerce_date(reference_date)

    months: List[str] = []
    y, m = current.year, current.month
    for _ in range(3):  # current month + next 2 months covers >= 60 days
        months.append(_month_key(y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1

    target_set = set(months)
    upcoming: List[Dict[str, Any]] = []
    for entry in mem.get("timeline_events", []):
        em = str(entry.get("month", "")).strip()
        if em in target_set:
            for ev in entry.get("events", []):
                upcoming.append({
                    "month": em,
                    "period": entry.get("period", em),
                    "fiscal_quarter": entry.get("fiscal_quarter", ""),
                    "event": ev,
                })
    return upcoming


def _filter_unresolved_catalysts_for_symbol(
    symbol: str,
    stock_meta: Optional[Dict[str, Any]],
    active_catalysts: Optional[Sequence[Any]],
    current: date,
) -> List[Any]:
    if not active_catalysts:
        return []
    raw = list(active_catalysts)
    if all(not isinstance(c, dict) for c in raw):
        ref_dt = datetime(current.year, current.month, current.day, 12, 0, tzinfo=timezone.utc)
        raw = resolve_active_catalysts(raw, reference_time=ref_dt)

    norm = _normalize_ticker(symbol).lower()
    tokens = {norm}
    if stock_meta:
        tokens.add(str(stock_meta.get("name", "")).strip().lower())
        for a in stock_meta.get("aliases", []):
            if a:
                tokens.add(str(a).strip().lower())
    tokens = {t for t in tokens if len(t) >= 4}

    matched: List[Any] = []
    for cat in raw:
        if isinstance(cat, dict):
            companies = cat.get("companies", ()) or ()
            headline = str(cat.get("headline") or cat.get("title") or "")
        else:
            companies = getattr(cat, "companies", ()) or ()
            headline = str(getattr(cat, "headline", "") or "")
        blob = f"{' '.join(str(c) for c in companies)} {headline}".lower()
        if not companies or any(t in blob for t in tokens):
            matched.append(cat)
    return matched


def _format_catalyst_line(cat: Any) -> str:
    if isinstance(cat, dict):
        ctype = cat.get("catalyst_type") or cat.get("category") or "CATALYST"
        sev = cat.get("severity") or ""
        headline = cat.get("headline") or cat.get("title") or ""
        obs = cat.get("observation_type")
    else:
        ctype = getattr(cat, "catalyst_type", "") or getattr(cat, "category", "") or "CATALYST"
        sev = getattr(cat, "severity", "") or ""
        headline = getattr(cat, "headline", "") or ""
        obs = getattr(cat, "observation_type", None)
    extra = f" [{sev}]" if sev else ""
    if obs:
        extra += f" (obs: {obs})"
    return f"[LIVE NEWS / ACTIVE CATALYST] {ctype}{extra}: {headline}"


def build_pharma_cdmo_memory_context(
    symbol: str,
    active_catalysts: Optional[Sequence[Any]] = None,
    current_date: Optional[date | datetime | str] = None,
    memory: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Build ground-truth injected memory context block for the Fact Agent prompt:
    - Stock entry from pharma_cdmo_memory.yaml (tier, valuation/PE, ROCE/OPM, guidance,
      10-point moat, KSM vulnerability, concentration risk, Yellow upgrade blocker)
    - Active unresolved catalysts (tagged separately as live news)
    - Upcoming 60-day items from timeline_events
    - Grounding rule instructing the Fact Agent never to hallucinate metrics
    """
    mem = memory if memory is not None else load_pharma_cdmo_memory()
    current = _coerce_date(current_date)
    stock = _find_stock_entry(symbol, mem)

    lines = [
        "=== PHARMA CDMO GROUND-TRUTH MEMORY SNAPSHOT ===",
        f"FACT GROUNDING RULE: {FACT_AGENT_GROUNDING_INSTRUCTION}",
        f"Reference Date: {current.isoformat()} | Snapshot Updated: {mem.get('last_updated', 'unknown')}",
    ]

    if stock:
        moats = "; ".join(str(m) for m in stock.get("moat_advantages", [])) or "N/A"
        risks = "; ".join(str(r) for r in stock.get("risks", [])) or "N/A"
        deals = "; ".join(str(d) for d in stock.get("trade_deal_beneficiaries", [])) or "None listed"
        pe_val = stock.get("ttm_pe_note") or stock.get("ttm_pe") or "N/A"
        lines.extend([
            f"Stock: {stock.get('name')} ({stock.get('symbol')}) | Segment: {stock.get('segment')} | Tier: {stock.get('tier')} ({stock.get('action')})",
            f"Valuation & PE: TTM PE {pe_val} ({stock.get('valuation', 'N/A')})",
            f"Profitability: ROCE {stock.get('roce_pct', 'N/A')}% | ROE {stock.get('roe_pct', 'N/A')}% | OPM {stock.get('opm_pct', 'N/A')}% | PAT {stock.get('pat_margin_pct', 'N/A')}%",
            f"Guidance: {stock.get('guidance', 'N/A')} | Niches: {stock.get('niches_score', 'N/A')} ({stock.get('niches_detail', 'N/A')})",
            f"Regulatory Status: {stock.get('regulatory_status', 'N/A')} | Utilization: {stock.get('utilization', 'N/A')}",
            f"10-Point Moat Advantages: {moats}",
            f"KSM Vulnerability: {stock.get('ksm_risk', 'N/A')}",
            f"Concentration & Key Risks: {risks}",
            f"Trade Deal Exposure: {deals}",
        ])
        if str(stock.get("tier", "")).upper() == "YELLOW" or stock.get("upgrade_blocker"):
            lines.append(f"YELLOW UPGRADE BLOCKER: {stock.get('upgrade_blocker') or 'Pending confirmation'}")
    else:
        lines.append(f"Stock: {symbol} — Not found in active pharma_cdmo memory watchlist (check Orange exclusion list).")

    # Active unresolved catalysts (tagged separately from memory snapshot)
    stock_cats = _filter_unresolved_catalysts_for_symbol(symbol, stock, active_catalysts, current)
    lines.append("")
    lines.append("=== LIVE NEWS / ACTIVE UNRESOLVED CATALYSTS ===")
    if stock_cats:
        for cat in stock_cats:
            lines.append(f"- {_format_catalyst_line(cat)}")
    else:
        lines.append("- None reported (live news feed clean / no unresolved catalyst overhang).")

    # Upcoming 60-day scheduled timeline catalysts
    upcoming = get_upcoming_60d_timeline_events(reference_date=current, memory=mem)
    lines.append("")
    lines.append("=== UPCOMING 60-DAY TIMELINE EVENTS ===")
    if upcoming:
        for ev in upcoming:
            lines.append(f"- [{ev['month']} | {ev['fiscal_quarter']}] {ev['event']}")
    else:
        lines.append("- No scheduled timeline events in the next 60 days.")

    return "\n".join(lines)


def build_pharma_cdmo_dual_horizon_fallback(
    symbol: str,
    bull_strength: float = 50.0,
    bear_strength: float = 50.0,
    memory: Optional[Dict[str, Any]] = None,
) -> tuple[str, str]:
    """Compute deterministic SWING HORIZON and COMPOUNDER HORIZON verdict lines."""
    mem = memory if memory is not None else load_pharma_cdmo_memory()
    stock = _find_stock_entry(symbol, mem)
    tier = str(stock.get("tier", "YELLOW")).upper() if stock else "YELLOW"
    pe_val = stock.get("ttm_pe") if stock else None
    blocker = stock.get("upgrade_blocker") if stock else None

    if pe_val is not None and float(pe_val) >= 70.0 and bull_strength <= bear_strength + 10:
        swing_label = "WAIT"
        swing_reason = f"High valuation (PE ~{float(pe_val):g}x) increases pre-earnings/execution swing drag."
    elif bull_strength > bear_strength:
        swing_label = "BULL"
        swing_reason = f"Evidence balance favors buyers ({bull_strength:.1f} vs {bear_strength:.1f})."
    elif bear_strength > bull_strength + 10:
        swing_label = "BEAR"
        swing_reason = f"Bear risk outweighs near-term setup ({bear_strength:.1f} vs {bull_strength:.1f})."
    else:
        swing_label = "WAIT"
        swing_reason = f"Mixed near-term signals ({bull_strength:.1f} vs {bear_strength:.1f}); wait for confirmation."

    if tier == "GREEN":
        comp_label = "ACCUMULATE ON DIPS"
        comp_reason = f"GREEN tier compounder (ROCE {stock.get('roce_pct')}%, {stock.get('niches_score')} niches, {stock.get('regulatory_status')})."
    else:
        comp_label = "WATCHLIST"
        comp_reason = f"YELLOW tier — blocked until: {blocker or 'upgrade criteria met'}."

    return (
        f"SWING HORIZON (2-8 weeks): [{swing_label} — {swing_reason}]",
        f"COMPOUNDER HORIZON (5-15 years): [{comp_label} — {comp_reason}]",
    )


def build_pharma_cdmo_fallback_card(
    symbol: str,
    active_catalysts: Optional[Sequence[Any]] = None,
    current_date: Optional[date | datetime | str] = None,
    memory: Optional[Dict[str, Any]] = None,
    bull_strength: float = 50.0,
    bear_strength: float = 50.0,
) -> str:
    """
    Deterministic snapshot fallback card used when AI APIs are unavailable.
    Explicitly labeled as snapshot fallback and renders stored 10-point memory card,
    active blockers/catalysts, upcoming 60-day timeline events, and dual-horizon verdict.
    """
    context_block = build_pharma_cdmo_memory_context(
        symbol=symbol,
        active_catalysts=active_catalysts,
        current_date=current_date,
        memory=memory,
    )
    swing_line, comp_line = build_pharma_cdmo_dual_horizon_fallback(
        symbol=symbol,
        bull_strength=bull_strength,
        bear_strength=bear_strength,
        memory=memory,
    )
    return "\n".join([
        "[SNAPSHOT FALLBACK — AI APIs Unavailable]",
        context_block,
        "",
        "=== DUAL-HORIZON VERDICT (Deterministic Fallback) ===",
        swing_line,
        comp_line,
    ])


def build_pharma_cdmo_agent_prompts(
    symbol: str,
    base_dossier_text: str,
    base_bear_system_prompt: str,
    base_arbiter_system_prompt: str,
    active_catalysts: Optional[Sequence[Any]] = None,
    current_date: Optional[date | datetime | str] = None,
    memory: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """Assemble enriched prompt payloads strictly for pharma_cdmo."""
    fact_context = build_pharma_cdmo_memory_context(
        symbol=symbol,
        active_catalysts=active_catalysts,
        current_date=current_date,
        memory=memory,
    )
    return {
        "fact_context": f"{base_dossier_text}\n\n{fact_context}",
        "bear_system_prompt": f"{base_bear_system_prompt}\n{PHARMA_CDMO_BEAR_PROMPT_EXTENSION}",
        "arbiter_system_prompt": f"{base_arbiter_system_prompt}\n{PHARMA_CDMO_ARBITER_PROMPT_EXTENSION}",
        "fallback_card": build_pharma_cdmo_fallback_card(
            symbol=symbol,
            active_catalysts=active_catalysts,
            current_date=current_date,
            memory=memory,
        ),
    }
