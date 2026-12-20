"""
Unit tests for the pharma_cdmo Pre-Setup Safety Gate (all 6 rules).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from scheme_intel.models import Article
from scheme_intel.catalyst import classify_cdmo
from scheme_intel.schemes.pharma_cdmo.memory import load_pharma_cdmo_memory
from scheme_intel.schemes.pharma_cdmo.safety_gate import (
    cdmo_setup_safety_gate,
    is_in_results_window,
    PROCEDURAL_483_NOTE,
    COMMISSIONING_DIP_WARNING,
)


def test_rule1_orange_exclusion_blocks_setup():
    memory = load_pharma_cdmo_memory()
    for sym in ("Cohance Lifesciences", "COHANCE.NS", "Piramal Pharma", "ANURAS.NS"):
        gated = cdmo_setup_safety_gate(
            symbol=sym,
            setup_dict={"status": "QUALIFIED"},
            memory=memory,
            active_catalysts=[],
            current_date="2026-12-20",
        )
        assert gated["status"] == "BLOCKED"
        assert gated["reason"] == "Orange Neglect Tier / Governance or Weak ROCE"
        assert "ORANGE_EXCLUSION" in gated["gate_triggered"]


def test_rule2_usfda_circuit_breaker_blocks_wl_and_data_integrity_483():
    memory = load_pharma_cdmo_memory()
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)

    # Mock USFDA_WL_OR_OAI blocking Divi's
    wl_art = Article(
        title="Divi's Laboratories receives USFDA Warning Letter at Unit 2",
        url="https://www.fda.gov/warning-letters/divislab",
        source="USFDA",
        published_at=now - timedelta(days=15),
    )
    wl_cat = classify_cdmo(wl_art, memory=memory)
    gated_divis = cdmo_setup_safety_gate(
        symbol="DIVISLAB.NS",
        setup_dict={"status": "QUALIFIED"},
        memory=memory,
        active_catalysts=[wl_cat],
        current_date=now,
    )
    assert gated_divis["status"] == "BLOCKED"
    assert gated_divis["reason"] == "Active USFDA Regulatory Risk"

    # Mock USFDA_FORM_483 with data integrity -> BLOCKED
    di_art = Article(
        title="Laurus Labs receives USFDA Form 483 citing data integrity issues",
        url="https://www.fda.gov/inspections/laurus",
        source="USFDA",
        published_at=now - timedelta(days=10),
    )
    di_cat = classify_cdmo(di_art, memory=memory)
    gated_di = cdmo_setup_safety_gate(
        symbol="LAURUSLABS.NS",
        setup_dict={"status": "QUALIFIED"},
        memory=memory,
        active_catalysts=[di_cat],
        current_date=now,
    )
    assert gated_di["status"] == "BLOCKED"
    assert gated_di["reason"] == "Active USFDA Regulatory Risk"

    # Minor procedural Form 483 -> NOT blocked, attaches SWING_NOTE
    proc_art = Article(
        title="Neuland Laboratories receives USFDA Form 483 with procedural observations",
        url="https://www.nseindia.com/filings/neuland-483",
        source="NSE",
        published_at=now - timedelta(days=10),
    )
    proc_cat = classify_cdmo(proc_art, memory=memory)
    gated_proc = cdmo_setup_safety_gate(
        symbol="NEULANDLAB.NS",
        setup_dict={"status": "QUALIFIED"},
        memory=memory,
        active_catalysts=[proc_cat],
        current_date=now,
    )
    assert gated_proc["status"] == "QUALIFIED"
    assert PROCEDURAL_483_NOTE in gated_proc["notes"]

    # Resolved procedural Form 483 (cleared by newer EIR) -> no note attached
    eir_art = Article(
        title="Neuland Laboratories USFDA EIR cleared",
        url="https://www.nseindia.com/filings/neuland-eir",
        source="NSE",
        published_at=now - timedelta(days=1),
    )
    eir_cat = classify_cdmo(eir_art, memory=memory)
    gated_cleared = cdmo_setup_safety_gate(
        symbol="NEULANDLAB.NS",
        setup_dict={"status": "QUALIFIED"},
        memory=memory,
        active_catalysts=[proc_cat, eir_cat],
        current_date=now,
    )
    assert gated_cleared["status"] == "QUALIFIED"
    assert PROCEDURAL_483_NOTE not in gated_cleared["notes"]


def test_rule3_high_pe_pre_earnings_downgrades_sai_life():
    memory = load_pharma_cdmo_memory()
    assert is_in_results_window(datetime(2027, 2, 1).date()) is True
    assert is_in_results_window(datetime(2027, 5, 15).date()) is True
    assert is_in_results_window(datetime(2027, 8, 1).date()) is True
    assert is_in_results_window(datetime(2027, 11, 10).date()) is True
    assert is_in_results_window(datetime(2026, 12, 20).date()) is False

    # Inside Jan 15 - Feb 14 window: SAILIFE (PE ~117) downgraded QUALIFIED -> WAITING
    gated = cdmo_setup_safety_gate(
        symbol="SAILIFE.NS",
        setup_dict={"status": "QUALIFIED"},
        memory=memory,
        active_catalysts=[],
        current_date="2027-02-01",
    )
    assert gated["status"] == "WAITING"
    assert any(
        w == "HIGH-PE EARNINGS LANDMINE (PE ~117x): Avoid chasing pre-results; wait for post-result consolidation."
        for w in gated["warnings"]
    )

    # Outside results window: stays QUALIFIED
    gated_ok = cdmo_setup_safety_gate(
        symbol="SAILIFE.NS",
        setup_dict={"status": "QUALIFIED"},
        memory=memory,
        active_catalysts=[],
        current_date="2026-12-20",
    )
    assert gated_ok["status"] == "QUALIFIED"
    assert not any("HIGH-PE EARNINGS LANDMINE" in w for w in gated_ok["warnings"])


def test_rule4_commissioning_dip_guard():
    memory = load_pharma_cdmo_memory()
    # Timeline milestone in next month (2028-03): Anthem Unit 4 Phase 1 commissioning
    gated_anthem = cdmo_setup_safety_gate(
        symbol="ANTHEM.NS",
        setup_dict={"status": "QUALIFIED"},
        memory=memory,
        active_catalysts=[],
        current_date="2028-02-20",
    )
    assert COMMISSIONING_DIP_WARNING in gated_anthem["warnings"]

    # Active PLANT_COMMISSIONING catalyst triggers warning even outside timeline month
    comm_art = Article(
        title="Laurus Labs announces commercial supplies start at LB4",
        url="https://www.nseindia.com/filings/laurus-lb4",
        source="NSE",
        published_at=datetime(2026, 12, 18, tzinfo=timezone.utc),
    )
    comm_cat = classify_cdmo(comm_art, memory=memory)
    gated_laurus = cdmo_setup_safety_gate(
        symbol="LAURUSLABS.NS",
        setup_dict={"status": "QUALIFIED"},
        memory=memory,
        active_catalysts=[comm_cat],
        current_date="2026-12-20",
    )
    assert COMMISSIONING_DIP_WARNING in gated_laurus["warnings"]


def test_rule5_yellow_blocker_attaches_to_senores():
    memory = load_pharma_cdmo_memory()
    gated = cdmo_setup_safety_gate(
        symbol="SENORES.NS",
        setup_dict={"status": "QUALIFIED"},
        memory=memory,
        active_catalysts=[],
        current_date="2026-12-20",
    )
    assert gated["blind_breakout_blocked"] is True
    assert any(w == "YELLOW_BLOCKER: Debtor days (187) must drop below 120." for w in gated["warnings"])
    assert any(w.startswith("CONCENTRATION/KSM_RISK:") for w in gated["warnings"])


def test_rule6_concentration_and_ksm_badges():
    memory = load_pharma_cdmo_memory()
    expected_snippets = {
        "BLUEJET.NS": "GE Healthcare",
        "ACUTAAS.NS": "Fermion",
        "NEULANDLAB.NS": "CMS",
        "INNOVACAP.NS": "High KSM Risk",
        "WINDLAS.NS": "High KSM Risk",
        "AKUMS.NS": "High KSM Risk",
    }
    for sym, snippet in expected_snippets.items():
        gated = cdmo_setup_safety_gate(
            symbol=sym,
            setup_dict={"status": "QUALIFIED"},
            memory=memory,
            active_catalysts=[],
            current_date="2026-12-20",
        )
        assert any(snippet in b for b in gated["risk_badges"]), f"Missing '{snippet}' badge for {sym}: {gated['risk_badges']}"


def test_live_stage2_catalyst_impact_triggers_usfda_circuit_breaker():
    from scheme_intel.stage2.models import CatalystImpact

    memory = load_pharma_cdmo_memory()
    impact_wl = CatalystImpact(
        catalyst_name="Divi's Laboratories receives USFDA Warning Letter",
        company="Divi's Laboratories",
        beneficiary_type="Direct",
        strength=90,
        rationale="USFDA Warning Letter issued for manufacturing facility.",
    )
    gated = cdmo_setup_safety_gate(
        symbol="DIVISLAB.NS",
        setup_dict={"status": "QUALIFIED_SETUP"},
        memory=memory,
        active_catalysts=[impact_wl],
        current_date="2026-12-20",
    )
    assert gated["status"] == "BLOCKED"
    assert gated["reason"] == "Active USFDA Regulatory Risk"
