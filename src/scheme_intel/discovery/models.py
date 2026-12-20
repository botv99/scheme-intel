"""
Models for Scheme Intel Dynamic Watchlist Discovery, Benchmarking, and Admin Proposals.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class BenchmarkScoreBreakdown(BaseModel):
    """5-Factor scoring breakdown for candidate evaluation."""
    scheme_relevance: float = Field(ge=0.0, le=25.0, description="Relation to scheme (0-25)")
    news_coverage: float = Field(ge=0.0, le=20.0, description="News coverage & velocity (0-20)")
    contract_value: float = Field(ge=0.0, le=25.0, description="Bulk order & contract value (0-25)")
    growth_potential: float = Field(ge=0.0, le=15.0, description="Growth multiplier & policy runway (0-15)")
    ai_deterministic: float = Field(ge=0.0, le=15.0, description="AI deterministic policy defensibility (0-15)")
    total_score: float = Field(ge=0.0, le=100.0, description="Total benchmark score (0-100)")

    relevance_notes: str = ""
    news_notes: str = ""
    contract_notes: str = ""
    growth_notes: str = ""
    ai_notes: str = ""


class ContractDetails(BaseModel):
    """Specific bulk order or contract awarded under the scheme."""
    title: str
    value_cr: Optional[float] = None  # Contract value in ₹ Crores
    contracting_agency: str = ""
    scope: str = ""
    date: Optional[str] = None
    source_url: str = ""


class NewsCitation(BaseModel):
    """Source news evidence linking company to scheme."""
    source: str
    title: str
    url: str = ""
    date: Optional[str] = None
    tier: int = 2
    summary: str = ""


class CandidateStock(BaseModel):
    """Unapproved or evaluated candidate stock discovered by scraper/web search."""
    symbol: str
    name: str
    scheme_id: str
    aliases: List[str] = Field(default_factory=list)
    sectors: List[str] = Field(default_factory=list)
    relationship_type: str = "BENEFICIARY"
    contract: Optional[ContractDetails] = None
    news: List[NewsCitation] = Field(default_factory=list)
    growth_thesis: str = ""
    benchmark_score: Optional[BenchmarkScoreBreakdown] = None
    status: str = "DISCOVERED"


class WatchlistProposal(BaseModel):
    """Formal proposal sent to admin for watchlist inclusion."""
    proposal_id: str
    scheme_id: str
    symbol: str
    name: str
    benchmark_score: float
    score_breakdown: BenchmarkScoreBreakdown
    contract_value_cr: Optional[float] = None
    contract_details: Optional[ContractDetails] = None
    growth_thesis: str = ""
    news_citations: List[NewsCitation] = Field(default_factory=list)
    ai_reasoning: str = ""  # Confidential internal AI audit reasoning
    public_rationale: str = ""  # Public safe rationale displayed to regular users
    status: str = "PENDING_ADMIN_APPROVAL"  # PENDING_ADMIN_APPROVAL, APPROVED, REJECTED, BELOW_BENCHMARK
    admin_notes: Optional[str] = None
    proposed_at: str
    resolved_at: Optional[str] = None
    resolved_by: Optional[str] = None


class AuditDetailReport(BaseModel):
    """Audit report with role-based access control (Admin vs Regular User)."""
    symbol: str
    name: str
    scheme_id: str
    is_admin_view: bool
    status: str
    public_rationale: str
    benchmark_score: Optional[float] = None
    score_breakdown: Optional[Dict[str, Any]] = None
    contract_value_cr: Optional[float] = None
    contract_details: Optional[Dict[str, Any]] = None
    confidential_ai_reasoning: Optional[str] = None
    proposals: List[Dict[str, Any]] = Field(default_factory=list)
