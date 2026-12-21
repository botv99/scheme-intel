from datetime import date, datetime, timezone

from scheme_intel.mega_trend.analyst import _facts, scoped_companies
from scheme_intel.mega_trend.company_memory import holding_memory, statement_memory
from scheme_intel.mega_trend.fundamentals import normalize_financials
from scheme_intel.mega_trend.snapshot import build_snapshot
from scheme_intel.schemes.registry import SchemeRegistry

AS_OF = datetime(2026, 12, 21, tzinfo=timezone.utc)
PUBLIC = "https://nseindia.com/source/example.pdf"


class FixtureProvider:
    def __init__(self, unavailable=False):
        self.unavailable = unavailable

    def benchmark(self):
        return {}

    def company(self, symbol):
        if self.unavailable:
            return {"failures": ["simulated outage"]}
        base = sum(map(ord, symbol))
        return {"source": {"url": f"https://example.com/financials/{symbol}"},
                "quarterly": [
                    {"period": "2026-09-30", "revenue": base, "ebitda": 25, "pat": 20, "diluted_eps": 3},
                    {"period": "2026-06-30", "revenue": base-5, "ebitda": 20, "pat": 15},
                    {"period": "2025-09-30", "revenue": base-10, "ebitda": 15, "pat": 10},
                ], "annual": [{"period": "2026-03-31", "revenue": 800, "ebit": 40, "pat": 20},
                             {"period": "2025-03-31", "revenue": 400, "pat": 15}],
                "balances": [{"period": "2026-03-31", "assets": 200, "current_liabilities": 100, "equity": 80}],
                "cash": [{"period": "2026-03-31", "cfo": 24, "free_cash_flow": 9}]}


def test_every_registered_ticker_keeps_its_history_independently_through_outage():
    schemes = SchemeRegistry.get_active_schemes()
    assert {s.id for s in schemes} >= {"gobardhan", "samudra_manthan", "pharma_cdmo"}
    expected = {st.symbol.upper() for s in schemes for st in s.watchlist}
    first = build_snapshot(schemes, {}, FixtureProvider(), as_of=AS_OF)
    second = build_snapshot(schemes, {}, FixtureProvider(True), previous=first,
                            as_of=AS_OF.replace(day=22))
    assert set(second["research_companies"]) == expected
    for symbol, card in second["research_companies"].items():
        assert card["financial_memory"]["symbol"] == symbol
        assert card["fundamentals"]["memory_status"] == "RETAINED_OR_IMPORTED"
        assert card["fundamentals"]["quarterly"][0]["revenue"] == sum(map(ord, symbol))
        assert card["fundamentals"]["quarterly"][0]["yoy"]["pat"] == 100
        assert card["fundamentals"]["annual"][0]["yoy"]["revenue"] == 100
        assert card["fundamentals"]["annual"][0]["roce_pct"] == 40
        assert card["fundamentals"]["annual"][0]["roe_pct"] == 25
        assert card["fundamentals"]["annual"][0]["cfo_pat"] == 1.2
        assert card["financial_memory"]["quarterly"][0]["observed_on"] == "2026-12-21"
        assert card["financial_memory"]["quarterly"][0]["source_url"].endswith(symbol)
        assert card["sector_lenses"]
    target = second["research_companies"]["DIVISLAB.NS"]
    facts = _facts(target, [], AS_OF.date(), query="Show Q2 FY27")
    assert any(r["kind"] == "Historical quarterly results" and r["date"] == "2026-09-30" for r in facts)
    facts = _facts(target, [], AS_OF.date(), query="Show FY2020")
    assert any("No comparable recorded annual" in r.get("text", "") for r in facts)


def test_retained_partial_period_and_cross_basis_no_false_yoy():
    today = date(2026, 12, 21)
    a = {"quarterly": [{"period": "2026-09-30", "pat": 30, "revenue": 100}],
         "source": {"url": PUBLIC}}
    memory = statement_memory("ABC.NS", a, {}, {}, today)
    b = {"quarterly": [{"period": "2026-09-30", "revenue": 110}], "source": {"url": PUBLIC}}
    c = statement_memory("ABC.NS", b, memory, {}, today.replace(day=22))
    assert c["quarterly"][0]["pat"] == 30
    assert c["quarterly"][0]["field_observed_on"] == {"pat": "2026-12-21", "revenue": "2026-12-22"}
    assert not statement_memory("XYZ.NS", {}, c, {}, today.replace(day=22))["quarterly"]
    rows = c["quarterly"] + [{"period": "2025-09-30", "pat": 15, "basis": "standalone"}]
    assert normalize_financials(rows, price=None, report_date=today)["quarterly"][0]["yoy"]["pat"] is None


def test_guidance_ownership_and_sector_evidence_keep_separate_provenance():
    schemes = SchemeRegistry.get_active_schemes()
    notes = {"companies": {"DIVISLAB.NS": {
        "guidance": [{"date": "2026-09-30", "title": "Old outlook", "valid_through": "2026-10-01",
                      "verification": "issuer_disclosure", "url": PUBLIC, "scheme_id": "pharma_cdmo"}],
        "sector_metrics": [{"date": "2026-12-12", "metric": "A planned line", "value": 10,
                            "unit": "units", "status": "announced_not_realized", "url": PUBLIC, "scheme_id": "pharma_cdmo"}],
    }}}
    snap = build_snapshot(schemes, {}, FixtureProvider(), as_of=AS_OF, evidence=notes)
    row = scoped_companies(snap["research_companies"], {"pharma_cdmo"})["DIVISLAB.NS"]
    assert row["guidance"][0]["status"] == "HISTORICAL"
    assert row["sector_metrics"][0]["status"] == "announced_not_realized"
    row["sector_metrics"].append({**row["sector_metrics"][0], "scheme_id": "gobardhan"})
    assert len(scoped_companies({"DIVISLAB.NS": row}, {"pharma_cdmo"})["DIVISLAB.NS"]["sector_metrics"]) == 1
    held = holding_memory([{"date": "2026-06-30", "fii_pct": 5, "url": PUBLIC},
                           {"date": "2025-09-30", "fii_pct": 4, "url": PUBLIC}],
                          [{"date": "2026-09-30", "fii_pct": 7, "url": PUBLIC}], [], AS_OF.date())
    assert held[0]["qoq_pp"] == {"fii_pct": 2}
    assert held[0]["yoy_pp"] == {"fii_pct": 3}


def test_existing_snapshot_is_valid_seed_after_upgrade():
    from scheme_intel.mega_trend.company_memory import lift_legacy_memory
    old = {"symbol": "ABC.NS", "sources": [{"url": PUBLIC}], "fundamentals": {
        "currency": "INR", "quarterly_unit": "INR", "quarterly": [{"period": "2026-09-30", "pat": 7}]}}
    memory = lift_legacy_memory(old, "2026-12-21")
    assert statement_memory("ABC.NS", {}, memory, {}, date(2026, 12, 22))["quarterly"][0]["pat"] == 7
    assert not statement_memory("ABC.NS", {}, memory, {}, date(2026, 12, 20))["quarterly"]
