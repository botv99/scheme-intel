"""Network-free fixture checks from incoming evidence to the Python Telegram entry point."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import requests

from scheme_intel.delivery.query_engine import ComplexQueryEngine
from scheme_intel.delivery.request_store import RequestStore
from scheme_intel.delivery.workflow_query_runner import process_workflow_query
from scheme_intel.intelligence_memory.models import IntelligenceSnapshot
from scheme_intel.mega_trend.analyst import scoped_companies
from scheme_intel.mega_trend.evidence import INDIA_TIME, attribute, build_intake, canonical_url, carry_evidence
from scheme_intel.mega_trend.fundamentals import normalize_financials
from scheme_intel.mega_trend.snapshot import build_snapshot
from scheme_intel.schemes.models import SchemeConfig, SchemeStock

NOW = datetime.now(timezone.utc)
TODAY = NOW.astimezone(INDIA_TIME).date()
DIVIS = SchemeStock(name="Divi's Laboratories", symbol="DIVISLAB.NS", aliases=["Divi's Labs"], rationale="Contract manufacturing")
OIL = SchemeStock(name="Oil India Limited", symbol="OIL.NS", aliases=["Oil India"])
ANTHEM = SchemeStock(name="Anthem Biosciences", symbol="ANTHEM.NS", aliases=["Anthem", "Anthem Bio"])
PRAJ = SchemeStock(name="Praj Industries Limited", symbol="PRAJIND.NS", aliases=["Praj Industries"])
CDMO = SchemeConfig(id="pharma_cdmo", name="Pharma CDMO", watchlist=[DIVIS, ANTHEM])
SAM = SchemeConfig(id="samudra_manthan", name="Samudra Manthan", watchlist=[OIL])
GOB = SchemeConfig(id="gobardhan", name="GOBARdhan", watchlist=[PRAJ])


def item(title, link, **kwargs):
    return {"title": title, "url": link, "date": TODAY.isoformat(), "source": "Fixture source", **kwargs}


COMPANY_NEWS = item("Divi's Laboratories reports quarterly results", "https://www.nseindia.com/files/divis-result.pdf",
                    issuer_symbol="DIVISLAB", scheme_id="pharma_cdmo")
POLICY_NEWS = item("Federal Register: BIOSECURE proposed rule", "https://www.federalregister.gov/documents/2026/pharma-rule",
                   scheme_id="pharma_cdmo")
OLD_WATCHLIST = item("Praj Industries signs CBG contract", "https://www.pib.gov.in/pressreleasepage.aspx?prid=980",
                     scheme_id="gobardhan")


def test_media_hints_and_generic_tickers_do_not_become_company_evidence():
    bad = [item("Crude oil rises on global supply risk", "https://example.com/oil", matched_stocks=["OIL"],
                issuer_symbol="OIL", scheme_id="samudra_manthan"),
           item("National anthem played before US insurance conference", "https://example.com/anthem", matched_stocks=["ANTHEM"]),
           item("ABC releases quarterly results", "https://www.nseindia.com.attacker.example/filing", issuer_symbol="DIVISLAB"),
           item("Divi's Laboratories reports earnings", "https://www.nseindia.com/companies-listing/corporate-filings-announcements")]
    company, policy = attribute(bad, [CDMO, SAM, GOB], TODAY)
    assert company == {} and policy == {}


def test_company_policy_and_conflicting_theme_are_distinct_routes():
    cross = item("Divi's Laboratories issues update", "https://www.nseindia.com/files/divis-out-of-scope.pdf",
                 issuer_symbol="DIVISLAB", scheme_id="samudra_manthan")
    firms, policy = attribute([COMPANY_NEWS, POLICY_NEWS, OLD_WATCHLIST, cross], [CDMO, SAM, GOB], TODAY)
    assert len(firms["DIVISLAB.NS"]) == 1
    assert firms["DIVISLAB.NS"][0]["match_reason"] == "exchange issuer symbol"
    assert not firms.get("OIL.NS") and len(firms["PRAJIND.NS"]) == 1
    assert policy["pharma_cdmo"][0]["relevance"] == "theme_context_only"
    assert all(row["url"] != POLICY_NEWS["url"] for rows in firms.values() for row in rows)


def test_canonicalization_removes_tracking_not_content_ids_and_retains_scope():
    original = "https://example.com/a?id=2&utm_source=foo#here"
    assert canonical_url(original) == "https://example.com/a?id=2"
    multi = SchemeConfig(id="second_pharma", name="Other Pharma", watchlist=[DIVIS])
    article = item("Divi's Laboratories records results", original)
    firms, _ = attribute([article, {**article, "url": "https://example.com/a?id=2&fbclid=x"}], [CDMO, multi], TODAY)
    rows = carry_evidence(firms["DIVISLAB.NS"], as_of=TODAY, max_age=7, allowed_schemes={CDMO.id, multi.id})
    assert len(rows) == 2 and len({r["evidence_id"] for r in rows}) == 1
    assert len(carry_evidence(rows, as_of=TODAY, max_age=7, allowed_schemes={CDMO.id})) == 1


def test_outage_and_aging_are_distinct_from_successful_empty_feeds():
    stamp = (NOW - timedelta(hours=40)).isoformat()
    s = build_intake({"generated_at": stamp, "source_health_records": [{"source": "PIB", "status": "EMPTY"}]}, NOW)
    assert s["status"] == "STALE" and s["generated_at"] != NOW.isoformat()
    current = {"generated_at": NOW.isoformat(),
               "source_health_records": [{"source": "PIB", "status": "EMPTY", "scheme_id": GOB.id},
                                         {"source": "USFDA", "status": "HTTP_403", "scheme_ids": [CDMO.id]}]}
    intake = build_intake(current, NOW)
    assert intake["status"] == "PARTIAL" and intake["failed_sources"] == [{"source": "USFDA", "scheme_id": CDMO.id}]
    assert build_intake({"generated_at": NOW.isoformat()}, NOW)["status"] == "UNKNOWN"
    assert build_intake({"generated_at": NOW.isoformat(), "source_health_records": [
        {"source": "Results RSS", "status": "FILTERED_EMPTY"}]}, NOW)["status"] == "READY"


def test_coverage_and_policy_survive_snapshot_serialization_and_old_unscoped_news_does_not():
    class Provider:
        def benchmark(self): return {}
        def company(self, _): return {}
    raw = {"generated_at": NOW.isoformat(), "news": [COMPANY_NEWS, POLICY_NEWS, OLD_WATCHLIST],
           "source_health_records": [{"source": "USFDA", "status": "HTTP_403", "scheme_id": CDMO.id},
                                     {"source": "PIB", "status": "OK", "scheme_id": GOB.id}]}
    prev = {"research_companies": {"DIVISLAB.NS": {"news": [item("UNSCOPED-OLD", "https://example.com/old")]}}}
    result = build_snapshot([CDMO, SAM, GOB], raw, Provider(), as_of=NOW, previous=prev)
    obj = IntelligenceSnapshot.model_validate_json(json.dumps(result))
    assert obj.intake["status"] == "PARTIAL"
    assert obj.schemes[CDMO.id].policy_news[0]["relevance"] == "theme_context_only"
    assert obj.schemes[GOB.id].intake_status == "READY"
    assert obj.schemes[SAM.id].intake_status == "UNKNOWN"
    assert obj.research_companies["DIVISLAB.NS"]["news_status"] == "PARTIAL"
    assert len(obj.research_companies["DIVISLAB.NS"]["news"]) == 1


def test_annual_roe_roce_no_longer_depend_on_cash_flow_coverage():
    f = normalize_financials([], price=25, report_date=TODAY, cash=[],
                             annual_income=[{"period": "2025-03-31", "pat": 15, "ebit": 18}],
                             balance={"period": "2025-03-31", "assets": 120, "current_liabilities": 20, "equity": 75})
    assert f["roce"] == 18 and f["roe"] == 20 and f["cash_flow"]["cfo_pat"] is None


def test_scoped_peer_metrics_do_not_reuse_other_themes():
    def row(symbol, sid, pe):
        return {"symbol": symbol, "name": symbol, "industry": "Industrials",
                "schemes": [{"id": sid}], "market": {"as_of": TODAY.isoformat()},
                "fundamentals": {"trailing_pe": pe, "peer_median_pe": 333, "peer_premium_pct": -99}}
    book = {"A": row("A", GOB.id, 10), "B": row("B", CDMO.id, 40), "C": row("C", CDMO.id, 50)}
    visible = scoped_companies(book, [GOB.id, CDMO.id], GOB.id)
    assert visible["A"]["fundamentals"]["peer_median_pe"] is None
    assert not visible["A"]["fundamentals"]["peers"]


def test_real_query_runner_uses_scoped_snapshot_and_delivers_one_private_reply(tmp_path, monkeypatch):
    class Provider:
        def benchmark(self): return {}
        def company(self, _): return {}
        def generate(self, **kwargs): raise RuntimeError("offline AI fixture")

    raw = {"generated_at": NOW.isoformat(), "news": [COMPANY_NEWS, POLICY_NEWS, OLD_WATCHLIST],
           "source_health_records": [{"source": "Exchange", "status": "OK"}]}
    snap = IntelligenceSnapshot.model_validate(build_snapshot([CDMO, SAM, GOB], raw, Provider(), as_of=NOW))
    retriever = SimpleNamespace(get_status=lambda: ("READY", snap, "fixture"))
    store = RequestStore(db_path=tmp_path / "requests.db")
    delivered = []
    def send(text, **kwargs):
        delivered.append((text, kwargs))
        return True
    def blocked(*_, **__):
        raise requests.RequestException("simulated feed outage")
    monkeypatch.setattr("scheme_intel.delivery.workflow_query_runner.send_telegram", send)
    monkeypatch.setattr("scheme_intel.mega_trend.analyst.requests.get", blocked)
    payload = {"request_id": "fixture-1", "chat_id": "12345", "user_id": "12345", "query": "What's new with DIVISLAB?",
               "symbol": "DIVISLAB.NS", "scheme_id": CDMO.id, "authorized_schemes": [CDMO.id, GOB.id]}
    ok = process_workflow_query(payload, request_store=store, retriever=retriever, query_engine=ComplexQueryEngine(provider_manager=Provider()))
    assert ok and len(delivered) == 1
    content, args = delivered[0]
    assert args["chat_ids"] == ["12345"]
    assert "Divi's Laboratories" in content and "pib.gov.in" not in content
    assert COMPANY_NEWS["url"] in content and POLICY_NEWS["url"] in content
    assert "fresh lookup unavailable" in content
    assert not process_workflow_query({**payload, "request_id": "fixture-group", "chat_id": "-100123"},
                                      request_store=store, retriever=retriever)
    assert len(delivered) == 1


def test_modern_request_never_falls_back_to_legacy_trade_analysis(tmp_path, monkeypatch):
    legacy = IntelligenceSnapshot(snapshot_id="old", generated_at=NOW.isoformat(), schema_version="1.0")
    retriever = SimpleNamespace(get_status=lambda: ("READY", legacy, "fixture"))
    sent = []
    monkeypatch.setattr("scheme_intel.delivery.workflow_query_runner.send_telegram",
                        lambda message, **kw: sent.append((message, kw)) or True)
    engine = SimpleNamespace(process_query=lambda **_: (_ for _ in ()).throw(AssertionError("old engine called")))
    payload = {"request_id": "fixture-old", "research_engine": "mega_trend", "chat_id": "12345",
               "query": "Any Pharma updates?", "scheme_id": CDMO.id, "authorized_schemes": [CDMO.id]}
    assert process_workflow_query(payload, request_store=RequestStore(db_path=tmp_path / "requests.db"),
                                  query_engine=engine, retriever=retriever)
    assert len(sent) == 1 and "No legacy trade analysis" in sent[0][0]
