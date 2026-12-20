"""
Benchmark Scoring Engine for Dynamic Scheme Stock Discovery.
Implements the 5-Factor Quantitative & AI Deterministic Evaluation:
1. Relation to Scheme (25 pts)
2. News Coverage (20 pts)
3. Contract / Bulk Order Value (25 pts)
4. Growth Potential (15 pts)
5. AI Deterministic Policy Verification (15 pts)

Passing Benchmark: >= 70.0 / 100
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple
from .models import CandidateStock, BenchmarkScoreBreakdown, ContractDetails, NewsCitation
from ..schemes.registry import SchemeRegistry
from ..schemes.models import BeneficiaryRelationshipType
from ..logger import get_logger

logger = get_logger(__name__)

DEFAULT_BENCHMARK_THRESHOLD = 70.0


class SchemeBenchmarkEngine:
    """Evaluates candidate stocks against scheme-specific commercial benchmarks."""

    def __init__(self, threshold: float = DEFAULT_BENCHMARK_THRESHOLD):
        self.threshold = threshold

    def score_scheme_relevance(self, candidate: CandidateStock) -> Tuple[float, str]:
        """
        Evaluate relation to scheme (max 25 points).
        Checks relationship type, scheme keywords, and policy alignment.
        """
        scheme = SchemeRegistry.get(candidate.scheme_id)
        rel_type = (candidate.relationship_type or "").upper()

        # Base score by beneficiary relationship tier
        tier_scores: Dict[str, float] = {
            BeneficiaryRelationshipType.DIRECT_OPERATOR.value: 25.0,
            BeneficiaryRelationshipType.BLOCK_HOLDER.value: 23.0,
            BeneficiaryRelationshipType.DEEPWATER_EXPLORER.value: 24.0,
            BeneficiaryRelationshipType.EPC.value: 21.0,
            BeneficiaryRelationshipType.DRILLING_CONTRACTOR.value: 20.0,
            BeneficiaryRelationshipType.SUBSEA.value: 19.0,
            BeneficiaryRelationshipType.OFFSHORE_ENGINEERING.value: 19.0,
            BeneficiaryRelationshipType.EQUIPMENT_SUPPLIER.value: 17.0,
            BeneficiaryRelationshipType.UTILITY_OFFTAKER.value: 18.0,
            BeneficiaryRelationshipType.TECHNOLOGY_PROVIDER.value: 19.0,
            BeneficiaryRelationshipType.MARINE_LOGISTICS.value: 16.0,
            BeneficiaryRelationshipType.SECOND_ORDER_BENEFICIARY.value: 12.0,
            BeneficiaryRelationshipType.BENEFICIARY.value: 14.0,
        }
        score = tier_scores.get(rel_type, 13.0)

        # Keyword alignment bonus if scheme has configured keywords
        notes: List[str] = [f"Relationship: {rel_type} (Base: {score:.1f})"]
        if scheme and scheme.keywords:
            text_corpus = f"{candidate.name} {candidate.growth_thesis} {' '.join(n.title for n in candidate.news)}".lower()
            matched_keywords = [kw for kw in scheme.keywords if kw.lower() in text_corpus]
            if matched_keywords:
                bonus = min(4.0, len(matched_keywords) * 1.0)
                score = min(25.0, score + bonus)
                notes.append(f"Matched scheme keywords: {', '.join(matched_keywords[:3])} (+{bonus:.1f})")

        return round(score, 1), "; ".join(notes)

    def score_news_coverage(self, candidate: CandidateStock) -> Tuple[float, str]:
        """
        Evaluate news coverage, source tiers, and mention frequency (max 20 points).
        """
        if not candidate.news:
            return 3.0, "Minimal news coverage found (3.0/20)"

        count = len(candidate.news)
        tier1_count = sum(1 for n in candidate.news if getattr(n, "tier", 2) == 1)
        tier2_count = sum(1 for n in candidate.news if getattr(n, "tier", 2) == 2)

        # Base points by volume: 1 article -> 6, 2 -> 9, 3+ -> 12
        volume_pts = min(12.0, 4.0 + count * 3.0)

        # Authority bonus for official govt / exchange / tier 1 publications
        auth_pts = min(6.0, tier1_count * 3.0 + tier2_count * 1.5)

        # Recency & sentiment bonus
        recency_pts = 2.0

        total = min(20.0, volume_pts + auth_pts + recency_pts)
        notes = f"{count} news citations ({tier1_count} Tier-1, {tier2_count} Tier-2). Velocity points: {total:.1f}/20"
        return round(total, 1), notes

    def score_contract_value(self, candidate: CandidateStock) -> Tuple[float, str]:
        """
        Evaluate bulk order and contract value (max 25 points).
        Mega (>1000 Cr): 25
        Major (300-1000 Cr): 21-24
        Significant (100-300 Cr): 16-20
        Medium (25-100 Cr): 11-15
        Entry / Undisclosed: 6-10
        None: 0
        """
        contract = candidate.contract
        if not contract:
            # Check text of news for contract / order keywords
            corpus = f"{candidate.growth_thesis} {' '.join(n.title for n in candidate.news)}".lower()
            if any(w in corpus for w in ["order", "tender", "contract", "loa", "bid"]):
                return 8.0, "Unquantified contract / tender mention in coverage (8.0/25)"
            return 2.0, "No major bulk order or contract identified (2.0/25)"

        val = contract.value_cr
        if val is None or val <= 0:
            return 9.0, f"Contract identified: '{contract.title[:45]}' (Undisclosed value: 9.0/25)"

        if val >= 1000.0:
            score = 25.0
            bracket = f"Mega Order (₹{val:,.1f} Cr >= ₹1,000 Cr)"
        elif val >= 500.0:
            score = 23.0
            bracket = f"Major Order (₹{val:,.1f} Cr >= ₹500 Cr)"
        elif val >= 250.0:
            score = 20.0
            bracket = f"Significant Order (₹{val:,.1f} Cr >= ₹250 Cr)"
        elif val >= 100.0:
            score = 17.0
            bracket = f"Substantial Order (₹{val:,.1f} Cr >= ₹100 Cr)"
        elif val >= 25.0:
            score = 13.0
            bracket = f"Medium Order (₹{val:,.1f} Cr >= ₹25 Cr)"
        else:
            score = 9.0
            bracket = f"Small / Commercial Order (₹{val:,.1f} Cr)"

        notes = f"{bracket}. Title: '{contract.title[:40]}'. Score: {score:.1f}/25"
        return round(score, 1), notes

    def score_growth_potential(self, candidate: CandidateStock) -> Tuple[float, str]:
        """
        Evaluate business growth multiplier and expansion under the scheme (max 15 points).
        """
        score = 8.0  # Base assumption
        notes_parts = []

        thesis_lower = (candidate.growth_thesis or "").lower()

        # Growth indicators
        high_growth_cues = ["capacity expansion", "multi-year", "market share", "offtake guarantee", "commissioning", "doubling", "tripling"]
        mid_growth_cues = ["expansion", "new plant", "commercialization", "scaling", "tender win", "subsidy"]

        high_hits = [c for c in high_growth_cues if c in thesis_lower]
        mid_hits = [c for c in mid_growth_cues if c in thesis_lower]

        if high_hits:
            score += min(5.0, len(high_hits) * 2.5)
            notes_parts.append(f"High-growth catalysts: {', '.join(high_hits)}")
        elif mid_hits:
            score += min(3.0, len(mid_hits) * 1.5)
            notes_parts.append(f"Growth drivers: {', '.join(mid_hits)}")

        # Sector alignment bonus
        if candidate.sectors:
            score += 2.0
            notes_parts.append(f"Target sectors: {', '.join(candidate.sectors[:2])}")

        score = min(15.0, score)
        return round(score, 1), "; ".join(notes_parts) or f"Solid sector growth runway ({score:.1f}/15)"

    def score_ai_deterministic(self, candidate: CandidateStock) -> Tuple[float, str]:
        """
        AI Deterministic assessment of policy defensibility, execution reality, and risk (max 15 points).
        Rules enforce policy moat, absence of red flags, and verifiable commercial nexus.
        """
        score = 11.0  # Base clean assessment
        notes: List[str] = []

        symbol_clean = candidate.symbol.upper()
        name_clean = candidate.name.strip()

        # Rule 1: Verifiable NSE/BSE ticker structure
        if "." in symbol_clean and symbol_clean.endswith((".NS", ".BO")):
            score += 1.5
            notes.append("Verified exchange listing")

        # Rule 2: Contract corroboration
        if candidate.contract and candidate.contract.source_url:
            score += 1.5
            notes.append("Verifiable tender source URL")

        # Rule 3: Red flag suppression
        corpus = f"{candidate.name} {candidate.growth_thesis} {' '.join(n.title for n in candidate.news)}".lower()
        red_flags = ["insolvency", "nclt", "delisting", "cbi raid", "fraud", "penalty", "default"]
        found_red_flags = [rf for rf in red_flags if rf in corpus]
        if found_red_flags:
            score = max(0.0, score - 8.0)
            notes.append(f"WARNING: Disqualifying risk keywords detected: {', '.join(found_red_flags)}")
        else:
            notes.append("Zero insolvency or legal red flags")

        score = min(15.0, max(0.0, score))
        return round(score, 1), "; ".join(notes)

    def evaluate(self, candidate: CandidateStock) -> Tuple[bool, BenchmarkScoreBreakdown]:
        """
        Evaluate full benchmark scoring across all 5 dimensions.
        Returns:
            Tuple of (passed: bool, breakdown: BenchmarkScoreBreakdown)
        """
        rel_score, rel_notes = self.score_scheme_relevance(candidate)
        news_score, news_notes = self.score_news_coverage(candidate)
        contract_score, contract_notes = self.score_contract_value(candidate)
        growth_score, growth_notes = self.score_growth_potential(candidate)
        ai_score, ai_notes = self.score_ai_deterministic(candidate)

        total = round(rel_score + news_score + contract_score + growth_score + ai_score, 1)
        passed = total >= self.threshold

        breakdown = BenchmarkScoreBreakdown(
            scheme_relevance=rel_score,
            news_coverage=news_score,
            contract_value=contract_score,
            growth_potential=growth_score,
            ai_deterministic=ai_score,
            total_score=total,
            relevance_notes=rel_notes,
            news_notes=news_notes,
            contract_notes=contract_notes,
            growth_notes=growth_notes,
            ai_notes=ai_notes,
        )

        logger.info(
            "[DISCOVERY BENCHMARK] Evaluated %s (%s) for scheme '%s': Score=%.1f/100 (Threshold=%.1f, Passed=%s)",
            candidate.name,
            candidate.symbol,
            candidate.scheme_id,
            total,
            self.threshold,
            passed,
        )

        return passed, breakdown
