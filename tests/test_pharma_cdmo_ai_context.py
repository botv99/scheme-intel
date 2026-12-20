"""
Unit test verifying pharma_cdmo AI multi-agent prompt enrichment,
dual-horizon verdict instructions, snapshot fallback continuity,
and byte-for-byte unchanged prompts for gobardhan.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from scheme_intel.models import Article
from scheme_intel.catalyst import classify_cdmo
from scheme_intel.stage2.models import Stock, TechnicalSnapshot, CandidateSetup, BullThesis
from scheme_intel.stage2.agents.base import BaseAgent
from scheme_intel.stage2.agents.bear import BearAgent, BEAR_SYSTEM_PROMPT
from scheme_intel.stage2.agents.arbitrator import ArbitratorAgent, ARBITRATOR_SYSTEM_PROMPT
from scheme_intel.schemes.pharma_cdmo.ai_context import (
    FACT_AGENT_GROUNDING_INSTRUCTION,
    build_pharma_cdmo_fallback_card,
)


class _CapturingProvider:
    """Minimal mock provider recording prompt and system_prompt passed by agents."""

    def __init__(self, should_fail: bool = False):
        self.calls = []
        self.should_fail = should_fail

    def generate_structured(self, prompt, schema, system_prompt="", temperature=0.2, caller=""):
        self.calls.append({"prompt": prompt, "system_prompt": system_prompt, "caller": caller})
        if self.should_fail:
            raise RuntimeError("Simulated LLM outage")
        raise RuntimeError("Capture complete — trigger deterministic fallback")


def _make_candidate(symbol: str, name: str, sectors: list[str]) -> CandidateSetup:
    stock = Stock(name=name, symbol=symbol, sectors=sectors)
    tech = TechnicalSnapshot(
        symbol=symbol,
        close=1500.0,
        open=1480.0,
        high=1515.0,
        low=1470.0,
        volume=500000,
        volume_avg=300000,
        volume_ratio=1.67,
        day_change_pct=1.35,
        sma20=1450.0,
        sma50=1400.0,
        rsi14=61.0,
        support=1420.0,
        resistance=1560.0,
        high_20d=1510.0,
        low_20d=1380.0,
        high_50d=1580.0,
        atr_14=32.0,
        atr_pct=2.1,
        volatility_regime="NORMAL",
        trend_status="BULLISH",
        performance_5d=2.5,
        performance_20d=6.8,
        data_timestamp="2026-12-20T15:30:00+05:30",
    )
    return CandidateSetup(
        stock=stock,
        technicals=tech,
        archetype="Breakout",
        score=78,
        rationale="Clean volume expansion above 20 DMA.",
        catalysts=[],
    )


def _dummy_bull(symbol: str, name: str) -> BullThesis:
    return BullThesis(
        symbol=symbol,
        company=name,
        core_thesis="Constructive swing momentum.",
        proposed_entry="₹1500-1515",
        expected_target=1650.0,
        invalidation_level=1420.0,
        technical_arguments=["Above 20 DMA"],
        catalyst_arguments=["Sector tailwind"],
        evidence_ids=["EV-TECH-01"],
    )


def test_pharma_cdmo_prompts_contain_memory_timeline_and_dual_horizon():
    provider = _CapturingProvider()
    bear = BearAgent(provider)
    arbiter = ArbitratorAgent(provider)
    cand = _make_candidate("SENORES.NS", "Senores Pharmaceuticals", ["Pharma", "CDMO"])
    bull = _dummy_bull("SENORES.NS", "Senores Pharmaceuticals")

    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    form_483 = classify_cdmo(Article(
        title="Senores Pharmaceuticals receives USFDA Form 483 procedural observation",
        url="https://www.nseindia.com/filings/senores",
        source="NSE",
        published_at=now - timedelta(days=5),
    ))

    bear.build_thesis(
        cand,
        bear.format_evidence_dossier(cand),
        bull,
        scheme_id="pharma_cdmo",
        active_catalysts=[form_483],
        current_date=now,
    )
    bear_call = provider.calls[0]
    assert FACT_AGENT_GROUNDING_INSTRUCTION in bear_call["prompt"]
    assert "Debtor days (187) must drop below 120." in bear_call["prompt"]
    assert "ROCE 15.1%" in bear_call["prompt"]
    assert "TTM PE ~40.6" in bear_call["prompt"]
    assert "[LIVE NEWS / ACTIVE CATALYST]" in bear_call["prompt"]
    assert "USFDA_FORM_483" in bear_call["prompt"]
    assert "UPCOMING 60-DAY TIMELINE EVENTS" in bear_call["prompt"]
    assert "2027-01" in bear_call["prompt"]
    assert "P/E > 70x" in bear_call["system_prompt"]
    assert "Cenexi" in bear_call["system_prompt"]
    assert "Chinese KSM" in bear_call["system_prompt"]
    assert "debtor days" in bear_call["system_prompt"]

    debate = arbiter.arbitrate(
        cand,
        arbiter.format_evidence_dossier(cand),
        bull,
        bear._fallback_thesis(cand, [], bull),
        scheme_id="pharma_cdmo",
        active_catalysts=[form_483],
        current_date=now,
    )
    arbiter_call = provider.calls[1]
    assert "SWING HORIZON (2-8 weeks)" in arbiter_call["system_prompt"]
    assert "COMPOUNDER HORIZON (5-15 years)" in arbiter_call["system_prompt"]
    # Fallback also contains dual-horizon verdict + labeled snapshot fallback card
    assert any("SWING HORIZON (2-8 weeks)" in c for c in debate.resolved_claims)
    assert any("COMPOUNDER HORIZON (5-15 years)" in c for c in debate.resolved_claims)
    assert any("[SNAPSHOT FALLBACK — AI APIs Unavailable]" in r.content for r in debate.rounds)

    fallback_card = build_pharma_cdmo_fallback_card("SENORES.NS", active_catalysts=[form_483], current_date=now)
    assert "[SNAPSHOT FALLBACK — AI APIs Unavailable]" in fallback_card
    assert "YELLOW UPGRADE BLOCKER" in fallback_card
    assert "UPCOMING 60-DAY TIMELINE EVENTS" in fallback_card


def test_gobardhan_prompt_payload_remains_unchanged():
    provider = _CapturingProvider()
    base = BaseAgent(provider)
    bear = BearAgent(provider)
    arbiter = ArbitratorAgent(provider)
    cand = _make_candidate("PRAJIND.NS", "Praj Industries", ["Bio-Energy"])
    bull = _dummy_bull("PRAJIND.NS", "Praj Industries")
    evidence = base.format_evidence_dossier(cand)

    dossier_default = base.format_dossier_text(cand, evidence)
    dossier_gob = base.format_dossier_text(cand, evidence, scheme_id="gobardhan")
    assert dossier_gob == dossier_default
    assert "PHARMA CDMO" not in dossier_gob

    bear.build_thesis(cand, evidence, bull, scheme_id="gobardhan")
    assert provider.calls[0]["system_prompt"] == BEAR_SYSTEM_PROMPT
    assert "PHARMA CDMO" not in provider.calls[0]["prompt"]

    debate = arbiter.arbitrate(cand, evidence, bull, bear._fallback_thesis(cand, evidence, bull), scheme_id="gobardhan")
    assert provider.calls[1]["system_prompt"] == ARBITRATOR_SYSTEM_PROMPT
    assert not any("SWING HORIZON" in c for c in debate.resolved_claims)
