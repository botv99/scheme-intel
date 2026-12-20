from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Optional

from .models import Article, Catalyst, resolve_source_tier

# ------------------------------------------------------------------
# Full 19 Catalyst Classifications (Phase 5)
# ------------------------------------------------------------------
# (score, category, duration, default_sentiment)
MATERIAL_EVENTS: dict[str, tuple[int, str, str, str]] = {
    # 1. Cabinet approval
    "cabinet approval": (95, "Cabinet approval", "long-term", "positive"),
    "cabinet approves": (95, "Cabinet approval", "long-term", "positive"),
    "ccca approves": (95, "Cabinet approval", "long-term", "positive"),
    # 2. Government policy
    "government policy": (90, "Government policy", "long-term", "positive"),
    "policy announcement": (90, "Government policy", "long-term", "positive"),
    "national bio-energy programme": (90, "Government policy", "long-term", "positive"),
    # 3. Scheme announcement
    "scheme announcement": (90, "Scheme announcement", "long-term", "positive"),
    "gobardhan": (88, "Scheme announcement", "long-term", "positive"),
    "satat": (88, "Scheme announcement", "long-term", "positive"),
    "scheme approved": (88, "Scheme announcement", "long-term", "positive"),
    # 4. Subsidy & Fund release
    "funds released": (90, "Subsidy", "medium-term", "positive"),
    "fund release": (90, "Subsidy", "medium-term", "positive"),
    "subsidy disbursed": (88, "Subsidy", "medium-term", "positive"),
    "cfa released": (88, "Subsidy", "medium-term", "positive"),
    "subsidy": (80, "Subsidy", "medium-term", "positive"),
    # 5. Order win
    "order win": (92, "Order win", "medium-term", "positive"),
    "bags order": (90, "Order win", "medium-term", "positive"),
    "wins contract": (90, "Order win", "medium-term", "positive"),
    "secures order": (90, "Order win", "medium-term", "positive"),
    "letter of award": (90, "Order win", "medium-term", "positive"),
    "contract awarded": (90, "Order win", "medium-term", "positive"),
    # 6. Tender
    "tender awarded": (85, "Tender", "medium-term", "positive"),
    "awarded tender": (85, "Tender", "medium-term", "positive"),
    "tender issued": (70, "Tender", "medium-term", "neutral"),
    "tender invited": (65, "Tender", "medium-term", "neutral"),
    "tender": (60, "Tender", "medium-term", "neutral"),
    # 7. Plant commissioning
    "commercial operation": (85, "Plant commissioning", "long-term", "positive"),
    "commissioned": (85, "Plant commissioning", "long-term", "positive"),
    "plant commissioned": (85, "Plant commissioning", "long-term", "positive"),
    "cod declared": (80, "Plant commissioning", "long-term", "positive"),
    # 8. Capacity expansion
    "capacity expansion": (82, "Capacity expansion", "long-term", "positive"),
    "expanded capacity": (82, "Capacity expansion", "long-term", "positive"),
    "ramping up production": (78, "Capacity expansion", "medium-term", "positive"),
    # 9. Capex
    "capex announced": (82, "Capex", "long-term", "positive"),
    "investment of rs": (80, "Capex", "long-term", "positive"),
    "capital expenditure": (80, "Capex", "long-term", "positive"),
    # 10. Pricing change
    "procurement price": (75, "Pricing change", "medium-term", "positive"),
    "price revision": (75, "Pricing change", "medium-term", "neutral"),
    "pricing formula": (70, "Pricing change", "medium-term", "neutral"),
    "cbg price hike": (80, "Pricing change", "medium-term", "positive"),
    # 11. Regulatory change
    "blending obligation": (80, "Regulatory change", "long-term", "positive"),
    "mandate": (75, "Regulatory change", "long-term", "neutral"),
    "cbg blending mandate": (85, "Regulatory change", "long-term", "positive"),
    "regulatory approval": (75, "Regulatory change", "medium-term", "positive"),
    # 12. JV / partnership
    "joint venture": (78, "JV / partnership", "long-term", "positive"),
    "partnership agreement": (75, "JV / partnership", "medium-term", "positive"),
    "mou signed": (65, "JV / partnership", "medium-term", "positive"),
    "memorandum of understanding": (55, "JV / partnership", "medium-term", "positive"),
    # 13. Acquisition
    "acquisition": (80, "Acquisition", "long-term", "positive"),
    "acquires stake": (80, "Acquisition", "long-term", "positive"),
    "stake acquisition": (80, "Acquisition", "long-term", "positive"),
    # 14. Results
    "quarterly results": (75, "Results", "short-term", "neutral"),
    "q1 results": (75, "Results", "short-term", "neutral"),
    "q2 results": (75, "Results", "short-term", "neutral"),
    "q3 results": (75, "Results", "short-term", "neutral"),
    "q4 results": (75, "Results", "short-term", "neutral"),
    "net profit surges": (85, "Results", "short-term", "positive"),
    "net loss": (75, "Results", "short-term", "negative"),
    # 15. Management commentary
    "management commentary": (72, "Management commentary", "medium-term", "neutral"),
    "management guidance": (75, "Management commentary", "medium-term", "positive"),
    "md says": (68, "Management commentary", "medium-term", "neutral"),
    "ceo outlook": (70, "Management commentary", "medium-term", "neutral"),
    # 16. Investor presentation
    "investor presentation": (65, "Investor presentation", "medium-term", "neutral"),
    "analyst meet": (65, "Investor presentation", "medium-term", "neutral"),
    # 17. Earnings call
    "earnings call": (70, "Earnings call", "medium-term", "neutral"),
    "concall transcript": (70, "Earnings call", "medium-term", "neutral"),
    "conference call": (68, "Earnings call", "medium-term", "neutral"),
    # 18. Analyst report
    "analyst report": (68, "Analyst report", "medium-term", "neutral"),
    "target price raised": (75, "Analyst report", "short-term", "positive"),
    "downgrade": (75, "Analyst report", "short-term", "negative"),
    "brokerage initiates": (68, "Analyst report", "medium-term", "neutral"),
    # 19. Industry development
    "industry development": (60, "Industry development", "medium-term", "neutral"),
    "cbg sector": (65, "Industry development", "medium-term", "neutral"),
    "biogas plant": (65, "Industry development", "medium-term", "neutral"),
}

SCHEME_KEYWORDS = {
    "GOBARdhan": ("gobardhan", "galvanizing organic bio-agro resources"),
    "SATAT": ("satat", "sustainable alternative towards affordable transportation"),
    "National Bioenergy": ("national bio-energy", "bioenergy programme", "mnre bioenergy"),
    "Ethanol Blending": ("ethanol blending", "ebp programme", "20% ethanol"),
    "CBG Blending Mandate": ("cbg blending obligation", "cbo mandate", "compressed biogas blending"),
}

SECTOR_KEYWORDS = {
    "Bio-Energy & CBG": ("cbg", "biogas", "biomass", "bio-cng", "bio energy", "methane"),
    "Ethanol & Distilleries": ("ethanol", "distillery", "distilleries", "grain-based", "molasses"),
    "City Gas Distribution": ("cgd", "cng station", "piped gas", "png", "city gas"),
    "EPC & Equipment": ("fermenter", "purification", "compressor", "epc contract", "technology provider"),
}

BUSINESS_SEGMENTS = {
    "Clean Fuels": ("cbg", "bio-cng", "ethanol", "green hydrogen"),
    "Engineering & Tech": ("process equipment", "brewery", "turnkey", "purification system"),
    "Gas Utility & CGD": ("city gas", "pipeline", "gas distribution", "cng station"),
    "Feedstock Supply": ("paddy straw", "pressmud", "agri waste", "cow dung"),
}


def _detect_scheme(text: str) -> str:
    for scheme, words in SCHEME_KEYWORDS.items():
        if any(w in text for w in words):
            return scheme
    return "GOBARdhan / General Biogas"


def _detect_sector(text: str) -> str:
    for sector, words in SECTOR_KEYWORDS.items():
        if any(w in text for w in words):
            return sector
    return "Renewable Energy / Biofuels"


def _detect_segment(text: str) -> str:
    for segment, words in BUSINESS_SEGMENTS.items():
        if any(w in text for w in words):
            return segment
    return "Bio-Energy"


def classify(article: Article, companies: list[dict], scheme_id: Optional[str] = None) -> Catalyst | None:
    """
    Classify an article into one of the 19 Stage 1 catalyst classifications.
    When scheme_id == 'pharma_cdmo', evaluates the 6 CDMO-specific categories first
    and falls back to the existing 19 categories if none match.
    """
    if scheme_id and scheme_id.strip().lower() == "pharma_cdmo":
        return classify_cdmo(article, companies)

    text = f"{article.title} {article.summary}".lower()

    # Match strongest material event pattern
    best_match = None
    best_score = -1
    best_term = ""
    best_cat = ""
    best_dur = "medium-term"
    best_sentiment = "neutral"

    for term, (score, cat, dur, sent) in MATERIAL_EVENTS.items():
        if term in text:
            if score > best_score:
                best_score = score
                best_match = (score, cat, dur, sent)
                best_term = term
                best_cat = cat
                best_dur = dur
                best_sentiment = sent

    if not best_match:
        return None

    # Identify matched watchlist companies
    names = []
    for company in companies:
        aliases = [company["name"], *company.get("aliases", [])]
        if any(alias.lower() in text for alias in aliases):
            names.append(company["name"])

    # Determine source tier
    tier = resolve_source_tier(article.source, article.url)
    if tier == 3 and getattr(article, "source_tier", None) is not None and article.source_tier != 3:
        tier = article.source_tier

    # Contextual metadata
    scheme = _detect_scheme(text)
    sector = _detect_sector(text)
    segment = _detect_segment(text)

    # Event date / Published date
    pub_iso = article.published_at.isoformat() if article.published_at else None
    rationale = f"Detected {best_cat} language ('{best_term}') in {article.source}."

    # Return Catalyst with full Phase 5 metadata
    return Catalyst(
        article=article,
        score=best_score,
        category=best_cat.lower(),
        rationale=rationale,
        companies=tuple(names),
        catalyst_type=best_cat,
        headline=article.title,
        published_at=pub_iso,
        event_date=pub_iso[:10] if pub_iso else None,
        confidence=float(best_score),
        sentiment_label=best_sentiment,
        expected_duration=best_dur,
        affected_business_segment=segment,
        related_scheme=scheme,
        related_sector=sector,
        source_tier=tier,
    )


# ------------------------------------------------------------------
# Pharma CDMO-specific 6 Catalyst Categories (isolated extension)
# Leaves the existing 19 MATERIAL_EVENTS categories completely intact.
# ------------------------------------------------------------------
CDMO_CATALYST_SPECS: dict[str, dict] = {
    "USFDA_WL_OR_OAI": {
        "score": 95,
        "severity": "CRITICAL_BEARISH",
        "persistent": True,
        "sentiment": "negative",
        "duration": "long-term",
        "terms": ("warning letter", "official action indicated", "usfda oai", " oai ", "import alert"),
    },
    "USFDA_EIR_CLEARED": {
        "score": 90,
        "severity": "HIGH_BULLISH",
        "persistent": False,
        "sentiment": "positive",
        "duration": "medium-term",
        "resolves": "USFDA_FORM_483",
        "terms": (
            "eir cleared",
            "eir received",
            "eir issued",
            "establishment inspection report",
            "usfda eir",
            "nai",
            "no action indicated",
            "inspection closed",
        ),
    },
    "USFDA_FORM_483": {
        "score": 88,
        "severity": "WATCH_SWING_DIP",
        "persistent": True,
        "sentiment": "negative",
        "duration": "medium-term",
        "terms": ("form 483", "usfda 483", "fda 483", "observations issued", "483 observation"),
    },
    "PROMOTER_PLEDGE_SELL": {
        "score": 85,
        "severity": "GOVERNANCE_RED_FLAG",
        "persistent": True,
        "sentiment": "negative",
        "duration": "long-term",
        "terms": ("promoter pledge", "pledge invoked", "pledged shares", "promoter stake sale", "promoter sell", "promoter stake trim"),
    },
    "KSM_TARIFF_BIOSECURE_SHIFT": {
        "score": 85,
        "severity": "SECTOR_MACRO",
        "persistent": True,
        "sentiment": "neutral",
        "duration": "long-term",
        "terms": (
            "biosecure",
            "biotechnology company of concern",
            "section 232 pharmaceutical",
            "pharmaceutical tariff",
            "anti-dumping",
            "bulk drug pli",
            "ksm",
            "india-us interim pact",
            "india-us trade",
            "ceta",
            "cepa",
            "eu fta",
            "wuxi",
        ),
    },
    "PLANT_COMMISSIONING": {
        "score": 82,
        "severity": "DUAL_HORIZON_COMMISSIONING_DIP",
        "persistent": True,
        "sentiment": "neutral",
        "duration": "long-term",
        "terms": ("commissioning", "commissioned", "commercial supplies", "commercial start", "cgmp-4", "unit 3 ramp", "unit 4", "bidar block 2"),
    },
}

PERSISTENT_CDMO_CATEGORIES: frozenset[str] = frozenset(
    cat for cat, spec in CDMO_CATALYST_SPECS.items() if spec["persistent"]
)

CDMO_RESOLUTION_MAP: dict[str, str] = {
    cat: str(spec["resolves"])
    for cat, spec in CDMO_CATALYST_SPECS.items()
    if spec.get("resolves")
}


def _match_cdmo_term(padded_text: str, term: str) -> bool:
    if term.startswith(" ") or term.endswith(" "):
        return term in padded_text
    if term.isalpha() and len(term) <= 4:
        return re.search(rf"\b{re.escape(term)}\b", padded_text) is not None
    return term in padded_text


def _map_ksm_tariff_stock_impacts(text: str, memory: Optional[dict] = None) -> dict[str, dict]:
    """Auto-map macro KSM/tariff/BIOSECURE impact using Stage 1 pharma_cdmo memory tags."""
    if memory is None:
        try:
            from .schemes.pharma_cdmo.memory import load_pharma_cdmo_memory
            memory = load_pharma_cdmo_memory()
        except Exception:
            return {}

    impacts: dict[str, dict] = {}
    is_ksm_event = any(k in text for k in ("ksm", "anti-dumping", "bulk drug pli", "api"))
    is_us_event = any(k in text for k in ("biosecure", "section 232", "india-us", "wuxi", "tariff"))
    is_uk_event = "ceta" in text
    is_canada_event = "cepa" in text
    is_eu_event = "eu fta" in text

    for stock in memory.get("stocks", []):
        sym = str(stock.get("symbol", ""))
        ksm_risk = str(stock.get("ksm_risk", "Moderate"))
        trade_deals = list(stock.get("trade_deal_beneficiaries", []))
        deals_lower = " ".join(d.lower() for d in trade_deals)

        notes: list[str] = []
        if is_ksm_event:
            ksm_lower = ksm_risk.lower()
            if "low" in ksm_lower:
                notes.append("Insulated/positive (Low KSM risk, backward integrated)")
            elif "high" in ksm_lower:
                notes.append("Input cost watch (High KSM risk, API buyer)")
            else:
                notes.append("Moderate KSM exposure")

        if is_us_event and ("india-us" in deals_lower or "us " in deals_lower):
            notes.append("US trade / BIOSECURE beneficiary")
        if is_uk_event and "uk" in deals_lower:
            notes.append("India-UK CETA beneficiary")
        if is_canada_event and "canada" in deals_lower:
            notes.append("India-Canada CEPA beneficiary")
        if is_eu_event and "eu" in deals_lower:
            notes.append("India-EU FTA beneficiary")

        impacts[sym] = {
            "name": stock.get("name", ""),
            "tier": stock.get("tier", ""),
            "ksm_risk": ksm_risk,
            "trade_deal_beneficiaries": trade_deals,
            "impact_note": "; ".join(notes) if notes else "Monitor macro spillover",
        }
    return impacts


def classify_cdmo(
    article: Article,
    companies: Optional[list[dict]] = None,
    memory: Optional[dict] = None,
) -> Catalyst | None:
    """
    Classify an article for the isolated pharma_cdmo scheme using the 6 CDMO-specific
    persistent/resolution catalyst rules, falling back to the 19 existing categories.
    """
    raw_text = f"{article.title} {article.summary}".lower()
    padded_text = f" {raw_text} "

    if companies is None:
        try:
            from .schemes.pharma_cdmo.memory import load_pharma_cdmo_memory
            mem = memory if memory is not None else load_pharma_cdmo_memory()
            companies = [
                {
                    "name": s["name"],
                    "symbol": s["symbol"],
                    "aliases": [s["symbol"].split(".")[0], *s.get("aliases", [])],
                }
                for s in mem.get("stocks", [])
            ]
        except Exception:
            companies = []

    matched_cat: Optional[str] = None
    matched_term = ""
    for cat in (
        "USFDA_WL_OR_OAI",
        "USFDA_EIR_CLEARED",
        "USFDA_FORM_483",
        "PROMOTER_PLEDGE_SELL",
        "KSM_TARIFF_BIOSECURE_SHIFT",
        "PLANT_COMMISSIONING",
    ):
        spec = CDMO_CATALYST_SPECS[cat]
        for term in spec["terms"]:
            if _match_cdmo_term(padded_text, term):
                matched_cat = cat
                matched_term = term.strip()
                break
        if matched_cat:
            break

    if not matched_cat:
        return classify(article, companies, scheme_id=None)

    spec = CDMO_CATALYST_SPECS[matched_cat]
    names: list[str] = []
    for company in companies:
        aliases = [company["name"], *company.get("aliases", [])]
        if any(alias.lower() in raw_text for alias in aliases if alias):
            names.append(company["name"])

    tier = resolve_source_tier(article.source, article.url)
    if tier == 3 and getattr(article, "source_tier", None) is not None and article.source_tier != 3:
        tier = article.source_tier

    data_integrity_flag: Optional[bool] = None
    observation_type: Optional[str] = None
    if matched_cat == "USFDA_FORM_483":
        data_integrity_flag = "data integrity" in raw_text
        observation_type = "data_integrity" if data_integrity_flag else "procedural"

    resolves_category = spec.get("resolves")
    stock_impacts = _map_ksm_tariff_stock_impacts(raw_text, memory=memory) if matched_cat == "KSM_TARIFF_BIOSECURE_SHIFT" else {}

    pub_iso = article.published_at.isoformat() if article.published_at else None
    rationale = f"Detected CDMO catalyst {matched_cat} ('{matched_term}') in {article.source}."
    if observation_type:
        rationale += f" Observation type: {observation_type}."

    return Catalyst(
        article=article,
        score=int(spec["score"]),
        category=matched_cat,
        rationale=rationale,
        companies=tuple(names),
        catalyst_type=matched_cat,
        headline=article.title,
        published_at=pub_iso,
        event_date=pub_iso[:10] if pub_iso else None,
        confidence=float(spec["score"]),
        sentiment_label=str(spec["sentiment"]),
        expected_duration=str(spec["duration"]),
        affected_business_segment="Pharma CDMO/CRDMO/CMO",
        related_scheme="pharma_cdmo",
        related_sector="Pharmaceuticals / CDMO",
        source_tier=tier,
        severity=str(spec["severity"]),
        persistent=bool(spec["persistent"]),
        data_integrity_flag=data_integrity_flag,
        observation_type=observation_type,
        resolves_category=str(resolves_category) if resolves_category else None,
        stock_impacts=stock_impacts,
    )
