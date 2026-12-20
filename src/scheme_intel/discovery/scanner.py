"""
Scheme Discovery Scanner.
Scrapes all ingestion layer sources (PIB, DGH, MNRE, CPPP tenders, Mint, FE, Moneycontrol, NSE/BSE)
and performs web search for companies winning contracts or bulk orders tied to government schemes.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set
from datetime import datetime, timezone
import requests

from .models import CandidateStock, ContractDetails, NewsCitation
from ..schemes.registry import SchemeRegistry
from ..schemes.models import SchemeConfig, BeneficiaryRelationshipType
from ..sources import fetch_rss, scan_page
from ..config import load_config
from ..logger import get_logger

logger = get_logger(__name__)

# Seed reference mapping for known listed Indian beneficiary companies that may emerge in scheme tenders
INDIAN_LISTED_BENEFICIARIES: Dict[str, Dict[str, Any]] = {
    "ADVAIT INFRATECH": {
        "symbol": "ADVAIT.NS",
        "name": "Advait Infratech Limited",
        "aliases": ["Advait", "Advait Infratech"],
        "sectors": ["Power Infrastructure", "Bio-Energy"],
        "relationship_type": BeneficiaryRelationshipType.EPC.value,
        "schemes": ["gobardhan"],
    },
    "ORGANIC RECYCLING": {
        "symbol": "ORGANICREC.BO",
        "name": "Organic Recycling Systems Ltd",
        "aliases": ["Organic Recycling", "ORS"],
        "sectors": ["Waste to Energy", "Bio-CNG"],
        "relationship_type": BeneficiaryRelationshipType.BENEFICIARY.value,
        "schemes": ["gobardhan"],
    },
    "ADANI TOTAL GAS": {
        "symbol": "ATGL.NS",
        "name": "Adani Total Gas Limited",
        "aliases": ["Adani Total Gas", "ATGL"],
        "sectors": ["City Gas Distribution", "CBG"],
        "relationship_type": BeneficiaryRelationshipType.UTILITY_OFFTAKER.value,
        "schemes": ["gobardhan"],
    },
    "MAHANAGAR GAS": {
        "symbol": "MGL.NS",
        "name": "Mahanagar Gas Limited",
        "aliases": ["MGL", "Mahanagar Gas"],
        "sectors": ["City Gas Distribution", "CBG"],
        "relationship_type": BeneficiaryRelationshipType.UTILITY_OFFTAKER.value,
        "schemes": ["gobardhan"],
    },
    "JINDAL DRILLING": {
        "symbol": "JINDCOT.NS",
        "name": "Jindal Drilling & Industries",
        "aliases": ["Jindal Drilling", "JINDCOT"],
        "sectors": ["Offshore Drilling", "Upstream Services"],
        "relationship_type": BeneficiaryRelationshipType.DRILLING_CONTRACTOR.value,
        "schemes": ["samudra_manthan"],
    },
    "SEAMEC": {
        "symbol": "SEAMECLTD.NS",
        "name": "SEAMEC Limited",
        "aliases": ["SEAMEC", "SEAMECLTD"],
        "sectors": ["Subsea Engineering", "Offshore Support Vessels"],
        "relationship_type": BeneficiaryRelationshipType.SUBSEA.value,
        "schemes": ["samudra_manthan"],
    },
    "DOLPHIN OFFSHORE": {
        "symbol": "DOLPHIN.NS",
        "name": "Dolphin Offshore Enterprises",
        "aliases": ["Dolphin Offshore", "DOLPHIN"],
        "sectors": ["Offshore Engineering", "Underwater Construction"],
        "relationship_type": BeneficiaryRelationshipType.OFFSHORE_ENGINEERING.value,
        "schemes": ["samudra_manthan"],
    },
    "LARSEN & TOUBRO": {
        "symbol": "LT.NS",
        "name": "Larsen & Toubro Limited",
        "aliases": ["L&T", "Larsen and Toubro"],
        "sectors": ["EPC", "Hydrocarbon Engineering"],
        "relationship_type": BeneficiaryRelationshipType.EPC.value,
        "schemes": ["samudra_manthan", "gobardhan"],
    },
}

CONTRACT_VALUE_REGEX = re.compile(
    r'(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d+)?)\s*(?:cr(?:ore)?|crores|mn|million|bn|billion)?',
    re.IGNORECASE,
)


class SchemeDiscoveryScanner:
    """Scrapes configured ingestion sources and searches the web for scheme-linked stocks with contracts."""

    def __init__(self, timeout: int = 10):
        self.timeout = timeout

    def scan_for_scheme(
        self,
        scheme_id: str,
        custom_web_articles: Optional[List[Dict[str, Any]]] = None,
    ) -> List[CandidateStock]:
        """
        Scan all ingestion layer sources and web articles for stocks linked to the specified scheme.
        Filters out stocks already in the scheme's active watchlist.
        """
        norm_scheme = scheme_id.strip().lower()
        scfg = SchemeRegistry.get(norm_scheme)
        if not scfg:
            logger.warning("[DISCOVERY SCANNER] Scheme '%s' not registered.", norm_scheme)
            return []

        existing_symbols = {s.symbol.upper().split(".")[0] for s in scfg.watchlist}
        existing_names = {s.name.lower() for s in scfg.watchlist}

        articles = self._harvest_sources(scfg, custom_web_articles)
        logger.info(
            "[DISCOVERY SCANNER] Harvested %d articles/documents for scheme '%s'",
            len(articles),
            norm_scheme,
        )

        candidates_map: Dict[str, CandidateStock] = {}

        for item in articles:
            text = f"{item.get('title', '')} {item.get('summary', '')} {item.get('content', '')}"
            matches = self._detect_candidate_entities(text, norm_scheme)

            for cand_meta in matches:
                sym_base = cand_meta["symbol"].upper().split(".")[0]
                if sym_base in existing_symbols or cand_meta["name"].lower() in existing_names:
                    # Already in watchlist - skip!
                    continue

                contract_info = self._extract_contract_details(text, item)
                citation = NewsCitation(
                    source=item.get("source", "Web Ingestion"),
                    title=item.get("title", "Government Policy & Order Announcement"),
                    url=item.get("url", ""),
                    date=item.get("published_at") or datetime.now(timezone.utc).isoformat()[:10],
                    tier=item.get("tier", 2),
                    summary=item.get("summary", "")[:200],
                )

                if sym_base not in candidates_map:
                    candidates_map[sym_base] = CandidateStock(
                        symbol=cand_meta["symbol"],
                        name=cand_meta["name"],
                        scheme_id=norm_scheme,
                        aliases=cand_meta.get("aliases", []),
                        sectors=cand_meta.get("sectors", []),
                        relationship_type=cand_meta.get("relationship_type", "BENEFICIARY"),
                        contract=contract_info,
                        news=[citation],
                        growth_thesis=f"Identified with contract/order exposure under {scfg.name}. {item.get('title', '')}",
                    )
                else:
                    existing = candidates_map[sym_base]
                    existing.news.append(citation)
                    if contract_info and (not existing.contract or (contract_info.value_cr or 0) > (existing.contract.value_cr or 0)):
                        existing.contract = contract_info

        return list(candidates_map.values())

    def _harvest_sources(
        self,
        scfg: SchemeConfig,
        custom_web_articles: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """Collect raw articles and documents across all configured sources."""
        articles: List[Dict[str, Any]] = []

        if custom_web_articles:
            articles.extend(custom_web_articles)

        # 1. Official scheme sources from SchemeRegistry
        for src in scfg.sources:
            if not src.enabled:
                continue
            try:
                if src.type == "rss":
                    feed_items = fetch_rss(src.url, keywords=scfg.keywords)
                    for fi in feed_items:
                        articles.append({
                            "source": src.name,
                            "title": fi.title,
                            "url": fi.url,
                            "published_at": fi.published_at.isoformat() if fi.published_at else None,
                            "summary": fi.summary or fi.title,
                            "tier": src.tier,
                        })
                elif src.type in ("html", "tender"):
                    page_items = scan_page(src.url, keywords=scfg.keywords)
                    for pi in page_items:
                        articles.append({
                            "source": src.name,
                            "title": pi.title,
                            "url": pi.url,
                            "published_at": pi.published_at.isoformat() if pi.published_at else None,
                            "summary": pi.summary or pi.title,
                            "tier": src.tier,
                        })
            except Exception as e:
                logger.debug("[DISCOVERY SCANNER] Error polling source %s: %s", src.id, e)

        # 2. Ingestion layer news sources (from config/watchlist.yaml if available)
        try:
            cfg = load_config()
            news_sources = cfg.get("ingestion", {}).get("news_sources", [])
            for ns in news_sources:
                feed_url = ns.get("rss")
                if feed_url:
                    try:
                        feed_items = fetch_rss(feed_url, keywords=scfg.keywords)
                        for fi in feed_items:
                            articles.append({
                                "source": ns.get("name", "Financial News"),
                                "title": fi.title,
                                "url": fi.url,
                                "published_at": fi.published_at.isoformat() if fi.published_at else None,
                                "summary": fi.summary or fi.title,
                                "tier": 2,
                            })
                    except Exception as e:
                        logger.debug("[DISCOVERY SCANNER] Error polling news source %s: %s", ns.get("name"), e)
        except Exception as e:
            logger.debug("[DISCOVERY SCANNER] Could not load ingestion config news: %s", e)

        return articles

    def _detect_candidate_entities(self, text: str, scheme_id: str) -> List[Dict[str, Any]]:
        """Detect Indian listed companies mentioned with scheme activities in text."""
        matches: List[Dict[str, Any]] = []
        text_upper = text.upper()

        for key, meta in INDIAN_LISTED_BENEFICIARIES.items():
            if scheme_id not in meta.get("schemes", [scheme_id]):
                continue

            # Check primary key or aliases
            found = key in text_upper
            if not found:
                for alias in meta.get("aliases", []):
                    if alias.upper() in text_upper:
                        found = True
                        break

            if found:
                matches.append(meta)

        return matches

    def _extract_contract_details(self, text: str, item: Dict[str, Any]) -> Optional[ContractDetails]:
        """Extract bulk order or tender details and amounts from article text."""
        order_keywords = ["order", "contract", "tender", "award", "loa", "epc", "mou", "bidding"]
        text_lower = text.lower()
        if not any(k in text_lower for k in order_keywords):
            return None

        # Look for ₹ or crore numbers
        val_cr: Optional[float] = None
        match = CONTRACT_VALUE_REGEX.search(text)
        if match:
            try:
                num_str = match.group(1).replace(",", "")
                val_cr = float(num_str)
            except Exception:
                val_cr = None

        return ContractDetails(
            title=item.get("title", "Scheme Order Announcement")[:100],
            value_cr=val_cr,
            contracting_agency=item.get("source", "Government Ministry / PSU"),
            scope=text[:250],
            date=item.get("published_at") or datetime.now(timezone.utc).isoformat()[:10],
            source_url=item.get("url", ""),
        )
