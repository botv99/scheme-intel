"""
Pharma CDMO Pre-Setup Safety Gate.
Fixes swing-trading blindspots (governance/Orange exclusions, USFDA regulatory risk,
high-P/E pre-earnings landmines, commissioning dips, Yellow blockers, and
concentration/KSM risk badges) strictly for scheme == 'pharma_cdmo'.

Zero modifications to DMA/RSI/MACD/ATR or 2:1 R:R math for any scheme.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ...reliability import resolve_active_catalysts
from .memory import load_pharma_cdmo_memory

# Known NSE ticker aliases for excluded ORANGE-tier stocks so both symbols and names match.
_ORANGE_TICKER_MAP: Dict[str, str] = {
    "JUBLPHARMA": "Jubilant Pharmova",
    "COHANCE": "Cohance Lifesciences",
    "SUVENPHAR": "Cohance Lifesciences",
    "ANURAS": "Anupam Rasayan",
    "ONESOURCE": "OneSource Specialty",
    "PPLPHARMA": "Piramal Pharma",
    "DCAL": "Dishman Carbogen Amcis",
    "INDSWFTLAB": "Ind-Swift Laboratories",
}

# Scheduled Indian pharma results windows: (start_month, start_day, end_month, end_day)
RESULTS_WINDOWS: Tuple[Tuple[int, int, int, int], ...] = (
    (1, 15, 2, 14),    # Q3 results
    (5, 1, 5, 30),     # Audited FY results
    (7, 25, 8, 14),    # Q1 results
    (10, 25, 11, 14),  # Q2 / H1 results
)

# Short risk badges for known concentration / high-KSM stocks
_CONCENTRATION_KSM_BADGES: Dict[str, str] = {
    "BLUEJET": "RISK_BADGE [BLUEJET]: High GE Healthcare (~63% hist.) concentration & recent promoter stake trim (-6.66% QoQ)",
    "ACUTAAS": "RISK_BADGE [ACUTAAS]: High Fermion client concentration",
    "NEULANDLAB": "RISK_BADGE [NEULANDLAB]: Concentrated CMS shipments — QoQ lumpiness",
    "INNOVACAP": "RISK_BADGE [INNOVACAP]: High KSM Risk (API buyer)",
    "WINDLAS": "RISK_BADGE [WINDLAS]: High KSM Risk (API buyer)",
    "AKUMS": "RISK_BADGE [AKUMS]: High KSM Risk (API buyer)",
}

_COMMISSIONING_TERMS: Tuple[str, ...] = (
    "commissioning",
    "commercial start",
    "commercial supplies",
    "phase 1 startup",
    "lb4",
    "krka",
    "block 2",
    "unit 4",
    "unit 3",
    "cgmp-4",
    "kathua",
    "mahad",
    "shameerpet",
    "apnar",
)

PROCEDURAL_483_NOTE = (
    "SWING_NOTE: Procedural Form 483 — watch oversold dip entry only after support holds"
)
COMMISSIONING_DIP_WARNING = (
    "COMMISSIONING DIP RISK: Short-term depreciation margin drag likely; avoid oversized swing, prime long-term dip-buy zone."
)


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


def is_in_results_window(current: date) -> bool:
    """Return True if current falls within one of the 4 scheduled quarterly results windows."""
    md = (current.month, current.day)
    for sm, sd, em, ed in RESULTS_WINDOWS:
        if (sm, sd) <= md <= (em, ed):
            return True
    return False


def _find_stock_in_memory(symbol: str, memory: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    norm = _normalize_ticker(symbol)
    clean_lower = (symbol or "").strip().lower()
    for stock in memory.get("stocks", []):
        s_sym = _normalize_ticker(str(stock.get("symbol", "")))
        s_name = str(stock.get("name", "")).strip().lower()
        s_aliases = [str(a).strip().lower() for a in stock.get("aliases", [])]
        if norm and s_sym == norm:
            return stock
        if clean_lower and (clean_lower == s_name or clean_lower in s_aliases):
            return stock
    return None


def _is_orange_excluded(symbol: str, memory: Dict[str, Any]) -> bool:
    norm = _normalize_ticker(symbol)
    clean_lower = (symbol or "").strip().lower()
    mapped_name = _ORANGE_TICKER_MAP.get(norm, "").lower()
    for entry in memory.get("excluded_orange_watchlist", []):
        e_name = str(entry.get("name", "")).strip().lower()
        e_sym = _normalize_ticker(str(entry.get("symbol", "")))
        if (e_sym and norm and e_sym == norm) or (clean_lower and clean_lower == e_name) or (mapped_name and mapped_name == e_name):
            return True
    return False


def _extract_catalyst_field(cat: Any, key: str, default: Any = None) -> Any:
    if isinstance(cat, dict):
        return cat.get(key, default)
    return getattr(cat, key, default)


def _catalyst_matches_stock(cat: Any, norm_ticker: str, stock_meta: Optional[Dict[str, Any]]) -> bool:
    tokens = {norm_ticker.lower()}
    if stock_meta:
        tokens.add(str(stock_meta.get("name", "")).strip().lower())
        tokens.add(str(stock_meta.get("symbol", "")).strip().lower())
        for alias in stock_meta.get("aliases", []):
            if alias:
                tokens.add(str(alias).strip().lower())
    tokens.discard("")

    companies = _extract_catalyst_field(cat, "companies", ()) or ()
    if isinstance(companies, str):
        companies = (companies,)
    for comp in companies:
        c_low = str(comp).strip().lower()
        if c_low in tokens or any(t in c_low or c_low in t for t in tokens if len(t) >= 4):
            return True

    cat_sym = _normalize_ticker(str(_extract_catalyst_field(cat, "symbol", "") or ""))
    if cat_sym and cat_sym == norm_ticker:
        return True

    headline = str(_extract_catalyst_field(cat, "headline", "") or _extract_catalyst_field(cat, "title", "") or _extract_catalyst_field(cat, "catalyst_name", "") or "").lower()
    rationale = str(_extract_catalyst_field(cat, "rationale", "") or "").lower()
    combined = f"{headline} {rationale}"
    return any(t in combined for t in tokens if len(t) >= 4)


def _has_data_integrity_issue(cat: Any) -> bool:
    di_flag = _extract_catalyst_field(cat, "data_integrity_flag", None)
    if di_flag is True:
        return True
    obs_type = str(_extract_catalyst_field(cat, "observation_type", "") or "").strip().lower()
    if obs_type == "data_integrity":
        return True
    text = " ".join([
        str(_extract_catalyst_field(cat, "catalyst_name", "") or ""),
        str(_extract_catalyst_field(cat, "headline", "") or ""),
        str(_extract_catalyst_field(cat, "title", "") or ""),
        str(_extract_catalyst_field(cat, "rationale", "") or ""),
    ]).lower()
    article = _extract_catalyst_field(cat, "article", None)
    if article is not None:
        text += f" {getattr(article, 'title', '')} {getattr(article, 'summary', '')}".lower()
    return "data integrity" in text


def _has_timeline_commissioning(
    norm_ticker: str,
    stock_meta: Optional[Dict[str, Any]],
    memory: Dict[str, Any],
    current: date,
) -> bool:
    curr_m = f"{current.year:04d}-{current.month:02d}"
    ny = current.year + (1 if current.month == 12 else 0)
    nm = 1 if current.month == 12 else current.month + 1
    next_m = f"{ny:04d}-{nm:02d}"
    target_months = (curr_m, next_m)

    match_tokens = {norm_ticker.lower()}
    if stock_meta:
        name_low = str(stock_meta.get("name", "")).strip().lower()
        match_tokens.add(name_low)
        if name_low:
            match_tokens.add(name_low.split()[0])
        for alias in stock_meta.get("aliases", []):
            al = str(alias).strip().lower()
            if len(al) >= 4:
                match_tokens.add(al)
    match_tokens = {t for t in match_tokens if len(t) >= 4}

    for entry in memory.get("timeline_events", []):
        if str(entry.get("month", "")).strip() not in target_months:
            continue
        for ev_text in entry.get("events", []):
            ev_low = str(ev_text).lower()
            if any(t in ev_low for t in match_tokens) and any(k in ev_low for k in _COMMISSIONING_TERMS):
                return True
    return False


def cdmo_setup_safety_gate(
    symbol: str,
    setup_dict: Dict[str, Any],
    memory: Optional[Dict[str, Any]] = None,
    active_catalysts: Optional[Sequence[Any]] = None,
    current_date: Optional[date | datetime | str] = None,
) -> Dict[str, Any]:
    """
    Evaluate all 6 pharma_cdmo pre-setup safety gates on a single setup dict.
    Returns a copy of setup_dict enriched with updated `status`, `reason`, `warnings`,
    `notes`, `risk_badges`, `gate_triggered`, and `blind_breakout_blocked`.
    """
    mem = memory if memory is not None else load_pharma_cdmo_memory()
    current = _coerce_date(current_date)
    norm_ticker = _normalize_ticker(symbol)

    result = dict(setup_dict)
    warnings: List[str] = list(result.get("warnings", []))
    notes: List[str] = list(result.get("notes", []))
    risk_badges: List[str] = list(result.get("risk_badges", []))
    gate_triggered: List[str] = list(result.get("gate_triggered", []))
    orig_status = str(result.get("status", "WAITING")).strip().upper()
    status = orig_status
    reason: Optional[str] = result.get("reason")

    # 1. Orange Exclusion Rule (hard REJECT)
    if _is_orange_excluded(symbol, mem):
        result.update({
            "status": "BLOCKED",
            "reason": "Orange Neglect Tier / Governance or Weak ROCE",
            "warnings": warnings,
            "notes": notes,
            "risk_badges": risk_badges,
            "gate_triggered": gate_triggered + ["ORANGE_EXCLUSION"],
            "blind_breakout_blocked": True,
        })
        return result

    stock_meta = _find_stock_in_memory(symbol, mem)

    # Filter Catalyst dataclass objects through resolve_active_catalysts so resolved 483s don't trigger!
    # Skip resolve_active_catalysts for CatalystImpact objects from Stage2Pipeline (lack catalyst_type/published_at).
    raw_cats = list(active_catalysts or [])
    if raw_cats and all(not isinstance(c, dict) and hasattr(c, "catalyst_type") and hasattr(c, "category") for c in raw_cats):
        ref_dt = datetime(current.year, current.month, current.day, 12, 0, tzinfo=timezone.utc)
        resolved_cats = resolve_active_catalysts(raw_cats, reference_time=ref_dt)
    else:
        resolved_cats = raw_cats

    stock_cats = [c for c in resolved_cats if _catalyst_matches_stock(c, norm_ticker, stock_meta)]

    # 2. USFDA Circuit Breaker
    has_procedural_483 = False
    has_commissioning_cat = False
    for cat in stock_cats:
        cat_type = str(_extract_catalyst_field(cat, "catalyst_type", "") or _extract_catalyst_field(cat, "category", "")).strip().upper()
        if not cat_type or cat_type == "GENERAL MARKET":
            raw_cat_text = " ".join([
                str(_extract_catalyst_field(cat, "catalyst_name", "") or ""),
                str(_extract_catalyst_field(cat, "headline", "") or ""),
                str(_extract_catalyst_field(cat, "rationale", "") or ""),
            ]).lower()
            if (
                "warning letter" in raw_cat_text
                or "import alert" in raw_cat_text
                or "official action indicated" in raw_cat_text
                or " oai" in raw_cat_text
            ):
                cat_type = "USFDA_WL_OR_OAI"
            elif "form 483" in raw_cat_text or "483 observation" in raw_cat_text:
                cat_type = "USFDA_FORM_483"
            elif "commissioning" in raw_cat_text or "commercial supplies" in raw_cat_text:
                cat_type = "PLANT_COMMISSIONING"
        if cat_type == "USFDA_WL_OR_OAI":
            result.update({
                "status": "BLOCKED",
                "reason": "Active USFDA Regulatory Risk",
                "warnings": warnings,
                "notes": notes,
                "risk_badges": risk_badges,
                "gate_triggered": gate_triggered + ["USFDA_CIRCUIT_BREAKER"],
                "blind_breakout_blocked": True,
            })
            return result
        if cat_type == "USFDA_FORM_483":
            if _has_data_integrity_issue(cat):
                result.update({
                    "status": "BLOCKED",
                    "reason": "Active USFDA Regulatory Risk",
                    "warnings": warnings,
                    "notes": notes,
                    "risk_badges": risk_badges,
                    "gate_triggered": gate_triggered + ["USFDA_CIRCUIT_BREAKER"],
                    "blind_breakout_blocked": True,
                })
                return result
            has_procedural_483 = True
        if cat_type == "PLANT_COMMISSIONING":
            has_commissioning_cat = True

    if has_procedural_483:
        if PROCEDURAL_483_NOTE not in notes:
            notes.append(PROCEDURAL_483_NOTE)
        gate_triggered.append("USFDA_PROCEDURAL_483_NOTE")

    # 3. High-P/E Pre-Earnings Landmine Guard
    ttm_pe = stock_meta.get("ttm_pe") if stock_meta else None
    if ttm_pe is not None and float(ttm_pe) >= 65.0 and is_in_results_window(current):
        pe_val = float(ttm_pe)
        pe_str = f"{int(pe_val)}" if pe_val.is_integer() else f"{pe_val:g}"
        pe_warning = (
            f"HIGH-PE EARNINGS LANDMINE (PE ~{pe_str}x): Avoid chasing pre-results; wait for post-result consolidation."
        )
        if pe_warning not in warnings:
            warnings.append(pe_warning)
        if status in ("QUALIFIED", "QUALIFIED_SETUP"):
            status = "WAITING"
            reason = pe_warning
        gate_triggered.append("HIGH_PE_EARNINGS_LANDMINE")

    # 4. Commissioning-Dip Guard
    if has_commissioning_cat or _has_timeline_commissioning(norm_ticker, stock_meta, mem, current):
        if COMMISSIONING_DIP_WARNING not in warnings:
            warnings.append(COMMISSIONING_DIP_WARNING)
        gate_triggered.append("COMMISSIONING_DIP_GUARD")

    # 5. Yellow Watchlist Blocker Banner
    blind_breakout_blocked = False
    if stock_meta and str(stock_meta.get("tier", "")).upper() == "YELLOW":
        blocker = str(stock_meta.get("upgrade_blocker") or "Pending execution confirmation").strip()
        ksm_risk = str(stock_meta.get("ksm_risk", "Unknown")).strip()
        risks_list = [str(r) for r in stock_meta.get("risks", [])]
        risks_summary = "; ".join(risks_list) if risks_list else "Monitor watch conditions"
        yellow_banner = f"YELLOW_BLOCKER: {blocker}"
        risk_summary = f"CONCENTRATION/KSM_RISK: KSM Risk={ksm_risk}; Risks={risks_summary}"
        if yellow_banner not in warnings:
            warnings.append(yellow_banner)
        if risk_summary not in warnings:
            warnings.append(risk_summary)
        blind_breakout_blocked = True
        gate_triggered.append("YELLOW_WATCHLIST_BLOCKER")

    # 6. Concentration & KSM Warning Tag
    badge = _CONCENTRATION_KSM_BADGES.get(norm_ticker)
    if badge and badge not in risk_badges:
        risk_badges.append(badge)
        gate_triggered.append("CONCENTRATION_KSM_BADGE")
    elif stock_meta and str(stock_meta.get("ksm_risk", "")).lower().startswith("high"):
        auto_badge = f"RISK_BADGE [{norm_ticker}]: High KSM Risk ({stock_meta.get('ksm_risk')})"
        if auto_badge not in risk_badges:
            risk_badges.append(auto_badge)
            gate_triggered.append("CONCENTRATION_KSM_BADGE")

    result.update({
        "status": status,
        "reason": reason,
        "warnings": warnings,
        "notes": notes,
        "risk_badges": risk_badges,
        "gate_triggered": gate_triggered,
        "blind_breakout_blocked": blind_breakout_blocked,
    })
    return result
