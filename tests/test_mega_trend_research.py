from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import yaml

from scheme_intel.delivery.query_engine import ComplexQueryEngine
from scheme_intel.intelligence_memory.models import IntelligenceSnapshot
from scheme_intel.mega_trend.analyst import answer_question, scoped_companies
from scheme_intel.mega_trend.flows import parse_delivery, parse_shareholding
from scheme_intel.mega_trend.fundamentals import normalize_financials
from scheme_intel.mega_trend.snapshot import build_snapshot, market_metrics
from scheme_intel.schemes.models import SchemeConfig, SchemeStock


NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
PERIODS = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"]
FINS = [{"period": d, "revenue": 1000-i*100, "ebitda": 100-i*10, "pat": 50-i*5, "diluted_eps": 5-i}
        for i, d in enumerate(PERIODS)]
STOCK = SchemeStock(name="Demo Manufacturing", symbol="DEMO.NS", rationale="Biogas equipment")


class Provider:
    def benchmark(self):
        return {"2026-12-17": 1000, "2026-12-18": 990}

    def company(self, symbol):
        return {"industry": "Machinery", "sector": "Industrials", "quarterly": FINS,
                "source": {"url": "https://example.com/filing", "name": "Reported financials"}}


def snapshot():
    data = {"prices": [{"symbol": STOCK.symbol, "date": "2026-12-18", "close": 140, "volume": 50,
                        "history": [{"date": "2026-12-17", "close": 145}]}],
            "news": [{"title": "Demo Manufacturing issues a filing", "date": "2026-12-19",
                      "url": "https://example.com/ann"}, {"title": "Demo Manufacturing old story", "date": "2026-12-01",
                      "url": "https://example.com/old"}]}
    return build_snapshot([SchemeConfig(id="one", name="First", watchlist=[STOCK]),
                           SchemeConfig(id="two", name="Second", watchlist=[STOCK])], data, Provider(), as_of=NOW)


def test_financials_same_period_trailing_value_and_gap():
    result = normalize_financials(FINS, price=140, report_date=NOW.date(),
                                  cash=[{"period": "2026-03-31", "cfo": 40}],
                                  annual_income=[{"period": "2026-03-31", "pat": 20, "ebit": 30}],
                                  balance={"period": "2026-03-31", "assets": 150, "current_liabilities": 50, "equity": 80})
    assert result["trailing_pe"] == 10
    assert result["cash_flow"]["cfo_pat"] == 2
    assert result["roce"] == 30
    assert result["quarterly"][0]["qoq"]["revenue"] == 11.11
    assert result["quarterly"][0]["yoy"]["revenue"] == 66.67
    assert normalize_financials(FINS[:1] + FINS[2:], price=140, report_date=NOW.date())["trailing_pe"] is None


def test_market_does_not_compare_mismatched_sessions():
    raw = {"date": "2026-12-18", "close": 90, "history": [{"date": "2026-12-17", "close": 100}]}
    assert market_metrics(raw, {"2026-12-18": 110}, NOW.date())["relative_change_pp"] is None
    assert market_metrics(raw, {"2026-12-17": 100, "2026-12-18": 95}, NOW.date())["relative_change_pp"] == -5
    assert market_metrics(raw, {}, date(2027, 1, 1))["status"] == "STALE"


def test_snapshot_multischeme_with_no_trade_prices():
    snap = snapshot()
    assert list(snap["research_companies"]) == [STOCK.symbol]
    company = snap["research_companies"][STOCK.symbol]
    assert {s["id"] for s in company["schemes"]} == {"one", "two"}
    assert {row["scheme_id"] for row in company["news"]} == {"one", "two"}
    assert len({row["evidence_id"] for row in company["news"]}) == 1
    assert company["fundamentals"]["trailing_pe"] == 10
    assert not {"target", "stop_loss", "trigger_price"} & set(snap["companies"][STOCK.symbol])
    assert snap["schema_version"] == "2.0"


def test_entitlements_filter_scoped_notes_and_overlap():
    formatted = snapshot()
    rows = formatted["research_companies"]
    rows[STOCK.symbol]["guidance"] = [{"scheme_id": "two", "title": "Only visible in two"}]
    visible = scoped_companies(rows, ["one"], "one")[STOCK.symbol]
    assert visible["guidance"] == []
    assert [s["id"] for s in visible["schemes"]] == ["one"]
    assert not scoped_companies(rows, ["one"], "two")
    assert not scoped_companies(rows, [])


def test_bad_llm_provenance_falls_back_without_old_trade_calls():
    company = snapshot()["research_companies"]
    bogus = '{"assessment":{"text":"unsupported","evidence_ids":[300]}}'
    provider = SimpleNamespace(generate=lambda **kw: SimpleNamespace(content=bogus))
    answer = answer_question("Why did DEMO fall?", company, provider=provider, fresh_lookup=lambda _: [], now=NOW)
    assert "Evidence summary only" in answer and "10.00x" in answer
    assert "unsupported" not in answer and "stop loss" not in answer.lower()


def test_query_engine_v2_uses_analyst(monkeypatch):
    mock = SimpleNamespace(generate=lambda **kw: SimpleNamespace(content="{}"))
    snapshot_model = IntelligenceSnapshot.model_validate(snapshot())
    called = {}
    def handler(query, rows, **kw):
        called.update(rows=rows, query=query)
        return "analyst result"
    monkeypatch.setattr("scheme_intel.mega_trend.analyst.answer_question", handler)
    answer = ComplexQueryEngine(provider_manager=mock).process_query("Why DEMO?", snapshot_model, scheme_id="two")
    assert answer == "analyst result"
    assert called["rows"][STOCK.symbol]["schemes"][0]["id"] == "two"


def test_snapshot_does_not_publish_scenario_lines():
    row = snapshot()["research_companies"][STOCK.symbol]
    assert "scenarios" not in row


def test_exchange_observation_parsers():
    csv = "SYMBOL, SERIES, DELIV_PER\nDEMO, EQ, 25.50\nBAD, EQ, 101\nOTHER, BE, 50"
    assert list(parse_delivery(csv, "2026-12-18", "https://example.com/deals")) == ["DEMO.NS"]
    html = """<section id="shareholding"><table><thead><tr><th></th><th>Jun 2026</th><th>Sep 2026</th></tr></thead>
    <tbody><tr><td>Promoters +</td><td>75%</td><td>74%</td></tr>
    <tr><td>FIIs +</td><td>3.5%</td><td>4.2%</td></tr></tbody></table></section>"""
    assert parse_shareholding(html, "https://example.com/hold")[1]["fii_pct"] == 4.2


def test_refresh_workflows_are_silent():
    for number in (1, 2, 3, 5):
        path = next(Path(".github/workflows").glob(f"0{number}-*.yml"))
        workflow = yaml.safe_load(path.read_text())
        steps = [step for job in workflow["jobs"].values() for step in job["steps"]]
        assert all("--send" not in step.get("run", "") and "TELEGRAM_BOT_TOKEN" not in step.get("env", {}) for step in steps)
        if number in (2, 3):
            assert any("scheme_intel.mega_trend.snapshot" in step.get("run", "") for step in steps)


def test_catalyst_memory_reuses_cdmo_persistence_not_automatic_clearance():
    from scheme_intel.mega_trend.catalysts import company_catalysts

    company = {"name": "Demo Manufacturing", "symbol": STOCK.symbol, "aliases": ["Demo Manufacturing"],
               "schemes": [{"id": "pharma_cdmo"}]}
    item = {"date": "2026-11-15", "title": "USFDA Warning Letter to Demo Manufacturing",
            "url": "https://www.fda.gov/example", "source": "USFDA"}
    result = company_catalysts(company, [], [item], NOW)
    assert result and result[0]["persistent"]
    assert result[0]["status"] == "needs_review" and result[0]["scheme_id"] == "pharma_cdmo"


def test_market_flows_csv_is_date_scoped_and_market_wide():
    from scheme_intel.mega_trend.flows import parse_market_flows_csv

    out = parse_market_flows_csv("Category, Date, Net Value (Crores)\nFII/FPI,18-Dec-2026,\"-1,200.50\"\nDII,18-Dec-2026,1230")
    assert len(out) == 1
    assert out[0]["fii_net_crore"] == -1200.5 and out[0]["dii_net_crore"] == 1230
    assert "symbol" not in out[0]


def test_pharma_profile_distinguishes_earning_from_building_and_omits_old_metrics():
    from scheme_intel.mega_trend.pharma import profile_from_memory, ownership_flags

    profile = profile_from_memory({"segment": "CDMO", "niches_detail": "1E: ADC; 2B: ADC, Biologics",
                                   "guidance": "20% volume (2yr)", "ttm_pe": 300, "roce_pct": 20}, "2026-12-20")
    assert profile["segment"] == "CDMO" and profile["earning_modalities"] == ["ADC"]
    assert profile["building_modalities"] == ["Biologics"] and "ttm_pe" not in profile
    assert profile["historical_guidance_note"] == "20% volume (2yr)"
    assert profile["classification"] == "prior_research_note_not_issuer_verified"
    flags = ownership_flags([{"date": "2026-09-30", "qoq_pp": {"promoter_pct": -3.2}, "pledge_pct": 31.0}])
    assert [flag["unit"] for flag in flags] == ["% of promoter holdings", "pp"]
    assert ownership_flags([{}]) == []


def test_comparable_subsegments_not_pooled_and_missing_pe_not_ranked():
    from scheme_intel.mega_trend.fundamentals import add_comparables

    def row(symbol, segment, pe):
        return {"symbol": symbol, "pharma_profile": {"segment": segment}, "industry": "Pharma",
                "market": {"as_of": "2026-12-18"}, "fundamentals": {"trailing_pe": pe, "peer_median_pe": None}}

    rows = {"A": row("A", "CDMO", 10), "B": row("B", "CDMO", 20),
            "C": row("C", "CDMO", 30), "X": row("X", "CMO", 40), "Y": row("Y", "CDMO", None)}
    add_comparables(rows)
    assert rows["A"]["fundamentals"]["peer_median_pe"] == 25
    assert rows["A"]["fundamentals"]["peer_basis"] == "Tracked CDMO peers"
    assert {peer["symbol"] for peer in rows["A"]["fundamentals"]["peers"]} == {"B", "C"}
    assert rows["X"]["fundamentals"]["peer_median_pe"] is None


def test_deploy_is_manual_and_fails_closed():
    workflow = yaml.load(Path(".github/workflows/deploy-cloudflare-worker.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert "refs/heads/main" in workflow["jobs"]["deploy"]["if"]
    assert "exit 1" in next(step["run"] for step in workflow["jobs"]["deploy"]["steps"] if "run" in step)


def test_retains_rolling_seven_days_and_observes_indian_market_calendar():
    scheme = SchemeConfig(id="one", name="First", watchlist=[STOCK])
    # 20:15 UTC is 01:45 the following date in India.
    first = {"news": [{"title": "Demo Manufacturing reports results", "url": "https://example.com/today",
                       "published_at": "2026-12-20T20:15:00Z"}]}
    before = build_snapshot([scheme], first, Provider(), as_of=NOW)
    row = before["research_companies"][STOCK.symbol]
    assert row["news"][0]["date"] == "2026-12-21"
    after = build_snapshot([scheme], {}, Provider(), as_of=datetime(2026, 12, 26, tzinfo=timezone.utc), previous=before)
    assert after["research_companies"][STOCK.symbol]["news"][0]["url"] == "https://example.com/today"
    expired = build_snapshot([scheme], {}, Provider(), as_of=datetime(2026, 12, 29, tzinfo=timezone.utc), previous=after)
    assert expired["research_companies"][STOCK.symbol]["news"] == []


def test_research_assimilates_recent_memory_and_ownership_deltas_without_scenarios():
    import json

    companies = snapshot()["research_companies"]
    row = companies[STOCK.symbol]
    row["shareholding"] = [{"date": "2026-09-30", "fii_pct": 9.6, "dii_pct": 12.4,
                            "qoq_pp": {"fii_pct": 1.1, "dii_pct": -0.2},
                            "url": "https://example.com/ownership"}]
    selected = {}
    def generate(**args):
        assert "Do not write bull/base/bear cases" in args["system_prompt"]
        facts = json.loads(args["prompt"])["evidence"]
        ownership = next(f for f in facts if f["kind"].startswith("Quarterly ownership"))
        earlier = next(f for f in facts if f["kind"] == "Seven-day news memory")
        today = next(f for f in facts if f["kind"] == "Today's news")
        assert "1.10 pp" in ownership["text"] and "-0.20 pp" in ownership["text"]
        selected.update(earlier=earlier, today=today)
        return SimpleNamespace(content=json.dumps({"answer": {"text": "The ownership filing shows a mixed change.",
                                                                "evidence_ids": [ownership["id"]]}}))

    reply = answer_question("/research DEMO what changed?", companies, now=NOW,
                            provider=SimpleNamespace(generate=generate),
                            fresh_lookup=lambda _: [{"date": "2026-12-21", "title": "Demo Manufacturing posts new notice",
                                                      "url": "https://example.com/today"}])
    assert selected["earlier"]["date"] == "2026-12-19" and selected["today"]["date"] == "2026-12-21"
    assert "Answer: The ownership filing shows a mixed change." in reply
    assert "https://example.com/ownership" in reply
    assert all(line not in reply for line in ("Bull:", "Base:", "Bear:"))
