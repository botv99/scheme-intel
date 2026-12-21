from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from scheme_intel.mega_trend.analyst import answer_question, scoped_companies
from scheme_intel.mega_trend.assessment import assessment_facts
from scheme_intel.mega_trend.snapshot import build_snapshot
from scheme_intel.mega_trend.swing import current_issuer_outlooks, swing_facts
from scheme_intel.schemes.registry import SchemeRegistry

TODAY = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
FILING = "https://nsearchives.nseindia.com/corporate/example.pdf"
PREMIUM = {"comparisons": [{"label": "same-scope peer median", "gap_pct": 32}]}
DISCOUNT = {"comparisons": [{"label": "same-scope peer median", "gap_pct": -32}]}


def _sample():
    return {
        "symbol": "TEST.NS", "name": "Example Corp", "news_status": "READY", "market": {},
        "schemes": [{"id": "pharma_cdmo", "name": "Pharma CDMO"}],
        "fundamentals": {"quarterly": [{"period": "2026-09-30", "yoy": {"pat": 17, "revenue": 21},
                        "qoq": {"pat": -3}, "yoy_pp": {"operating_margin_pct": 2.5}}],
                        "annual": [{"period": "2026-03-31", "free_cash_flow": 80_000_000,
                                    "source_url": FILING, "basis": "consolidated",
                                    "yoy": {"free_cash_flow": 60}},
                                   {"period": "2025-03-31", "free_cash_flow": 50_000_000,
                                    "source_url": FILING, "basis": "consolidated"}]},
        "guidance": [{"date": "2026-11-02", "valid_through": "2027-03-31", "metric": "revenue_growth",
                      "scheme_id": "pharma_cdmo", "status": "IN_HORIZON", "verification": "issuer_disclosure",
                      "title": "FY27 revenue growth outlook lifted to 30%", "direction": "raised", "url": FILING}],
    }


def test_premium_is_not_a_veto_and_counter_evidence_is_included():
    facts = swing_facts(_sample(), TODAY, PREMIUM, "pharma_cdmo")
    text = facts[0]["text"]
    for phrase in ("even at a premium", "PAT YoY +17.00%", "Operating margin YoY +2.50 pp",
                   "FY free cash flow +8.00 cr", "FY free cash flow YoY +60.00%", "raised outlook",
                   "PAT QoQ", "seasonality", "32.0% peer premium", "Reassess"):
        assert phrase in text
    assert any(row.get("url") == FILING for row in facts[1:])


def test_discount_is_not_enough_if_profit_margins_and_cash_are_weak():
    c = _sample()
    recent = c["fundamentals"]["quarterly"][0]
    recent["yoy"] = {"pat": -20, "revenue": 9}
    recent["yoy_pp"] = {"operating_margin_pct": -2}
    c["fundamentals"]["annual"][0].update(free_cash_flow=-20_000_000, yoy={"free_cash_flow": -140})
    text = swing_facts(c, TODAY, DISCOUNT)[0]["text"]
    assert "Wait for better operating evidence" in text
    assert "cheap is not a thesis" in text
    assert "cash conversion and disclosed capex" in text


def test_operative_guidance_needs_horizon_scope_provenance_and_current_status():
    c = _sample()
    good = c["guidance"][0]
    c["guidance"].extend([{**good, "scheme_id": "gobardhan", "title": "Cross-scope growth"},
                          {**good, "valid_through": "2026-10-01", "title": "Expired growth"},
                          {**good, "status": "SUPERSEDED", "title": "Superseded growth"},
                          {**good, "url": "https://random.example/item", "title": "Speculative growth"}])
    assert list(current_issuer_outlooks(c, TODAY, "pharma_cdmo")) == [good]


def test_milestone_window_is_not_a_scheduled_event_and_renders_without_model():
    c = _sample()
    c["guidance"].append({**c["guidance"][0], "metric": "milestone", "title": "Proposed new line",
                          "window": "Q1 FY28", "valid_through": "2027-06-30"})
    facts = assessment_facts(c, {c["symbol"]: c}, TODAY, "pharma_cdmo")
    assert any(row["kind"] == "Issuer milestone window, not a fixed date" for row in facts)
    assert not any(row["kind"] == "Officially scheduled checkpoint" for row in facts)
    reply = answer_question("/research TEST swing case and catalysts", {c["symbol"]: c}, provider=None,
                            explicit=c["symbol"], fresh_lookup=lambda _: [], now=NOW,
                            scheme={"scheme_id": "pharma_cdmo", "name": "Pharma CDMO"})
    assert "Operating evidence supports further review" in reply
    assert "Q1 FY28" in reply and "not a fixed date" in reply


def test_filing_backfill_covers_every_registered_ticker_without_offshore_demerger_misattribution():
    class Provider:
        def company(self, _):
            return {}
        def benchmark(self):
            return {}
    schemes = SchemeRegistry.get_active_schemes()
    evidence = yaml.safe_load((Path(__file__).parents[1]/"config/research_evidence.yaml").read_text())
    expected = {c.symbol.upper() for s in schemes for c in s.watchlist}
    assert set(evidence["companies"]) == expected and len(expected) == 25
    snap = build_snapshot(schemes, {}, Provider(), as_of=NOW, evidence=evidence)
    companies = snap["research_companies"]
    vedl = scoped_companies(companies, ["samudra_manthan"])["VEDL.NS"]
    assert "VOGL" in vedl["schemes"][0]["rationale"]
    assert vedl["schemes"][0]["historical_only"] is True
    assert not vedl.get("guidance")
    assert any(r["verification"] == "issuer_disclosure" for r in companies["TRUALT.NS"]["guidance"])
    assert any(r["verification"] == "issuer_disclosure" for r in companies["ACUTAAS.NS"]["guidance"])
    assert any(r.get("event_date") == "2026-12-22" for r in companies["OIL.NS"]["events"])
    assert not any(r["verification"] != "issuer_disclosure" for c in companies.values() for r in c.get("guidance", []))


def test_demerger_cannot_produce_a_mixed_basis_pe_or_growth_call():
    class Provider:
        def company(self, _):
            return {"quarterly": [{"period": p, "pat": 10+i, "diluted_eps": 3} for i,p in enumerate(
                ("2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"))]}
        def benchmark(self):
            return {}
    scheme = [s for s in SchemeRegistry.get_active_schemes() if s.id == "samudra_manthan"]
    ev = yaml.safe_load((Path(__file__).parents[1]/"config/research_evidence.yaml").read_text())
    price = {"symbol": "VEDL.NS", "date": "2026-12-21", "close": 300}
    card = build_snapshot(scheme, {"prices": [price]}, Provider(), as_of=NOW,
                          evidence=ev)["research_companies"]["VEDL.NS"]
    assert card["fundamentals"]["trailing_pe"] is None
    assert card["fundamentals"]["quarterly"][0]["yoy"] == {}
    assert card["fundamentals"]["quarterly"][0]["pat"] is not None
    assert any("restructuring" in r["text"].lower() for r in
               assessment_facts(card, {"VEDL.NS": card}, TODAY, "samudra_manthan"))
