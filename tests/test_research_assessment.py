from datetime import date, datetime, timezone
from types import SimpleNamespace

from scheme_intel.mega_trend.analyst import answer_question, _synthesize
from scheme_intel.mega_trend.assessment import exchange_calendar, upcoming_checks, valuation_context, watchlist_pulse

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
DAY = NOW.date()
FILING = "https://nsearchives.nseindia.com/corporate/demo.pdf"


def company(sym, multiple=12, daily=4, *, start="2026-12-18", close="2026-12-21"):
    return {"symbol": sym, "name": ("Example Biogas" if sym == "TEST.NS" else sym),
            "schemes": [{"id": "gobardhan", "name": "GOBARdhan"}], "news_status": "READY",
            "market": {"as_of": close, "status": "AVAILABLE", "comparable_windows": {
                "1d": {"start": start, "stock_pct": daily, "benchmark_pct": 1}},
                "relative_change_pp": 3, "volume_ratio": 2},
            "fundamentals": {"trailing_pe": multiple, "ttm_period": "2026-09-30", "ttm_eps": 10,
                             "peers": [{"symbol": "OTHER1.NS"}, {"symbol": "OTHER2.NS"}],
                             "observed_pe_median": 10, "observed_pe_count": 10,
                             "quarterly": [{"period": "2026-09-30", "yoy": {"pat": -8}}],
                             "cash_flow": {"cfo_pat": .5}}, "quality": {"score": 7}}


def test_relative_valuation_is_not_fair_value_and_filters_stale_comparables():
    current = company("TEST.NS")
    members = {"OTHER1.NS": company("OTHER1.NS", 14), "OTHER2.NS": company("OTHER2.NS", 16)}
    assessment = valuation_context(current, DAY, members)
    assert {row["label"]: row["gap_pct"] for row in assessment["comparisons"]} == {
        "same-scope peer median": -20, "own observed P/E median": 20,
    }
    assert any("PAT fell" in note for note in assessment["cautions"])
    members["OTHER1.NS"]["fundamentals"]["ttm_period"] = "2024-09-30"
    assert len(valuation_context(current, DAY, members)["comparisons"]) == 1
    current["fundamentals"]["ttm_eps"] = -1
    assert "not a meaningful" in valuation_context(current, DAY, members)["reason"]


def test_watchlist_requires_same_dates_and_adequate_coverage():
    group = {"TEST.NS": company("TEST.NS", daily=100), "O1": company("X1", daily=-1),
             "O2": company("X2", daily=2), "O3": company("X3", daily=5)}
    pulse = watchlist_pulse(group, DAY, exclude="TEST.NS")["1d"]
    assert (pulse["median_pct"], pulse["relative_pp"], pulse["advancers"], pulse["member_count"]) == (2, 1, 2, 3)
    group["old"] = company("OLD", daily=99)
    group["old"]["schemes"][0]["historical_only"] = True
    assert watchlist_pulse(group, DAY, exclude="TEST.NS")["1d"] == pulse
    group["O3"] = company("X3", start="2026-12-17")
    assert not watchlist_pulse(group, DAY, exclude="TEST.NS")


def test_filing_date_must_be_a_future_explicit_calendar_date():
    entry = {"title": "Notice of Board Meeting on 15-01-2027", "date": "2026-12-21", "url": FILING,
             "scheme_id": "gobardhan", "match_reason": "exchange issuer symbol"}
    assert exchange_calendar([{**entry, "title": "Outcome of Board Meeting on 15-01-2027"}], DAY) == []
    assert exchange_calendar([{**entry, "date": "2026-12-22"}], DAY) == []
    assert exchange_calendar([{**entry, "url": "https://publisher.example/meeting"}], DAY) == []
    issuer = exchange_calendar([entry], DAY)[0]
    putative = {"date": "2026-12-20", "event_date": "2027-02-01", "url": "https://publisher.example/event",
                "title": "Commissioning mentioned by press", "scheme_id": "gobardhan"}
    unscoped = {**putative, "scheme_id": "samudra_manthan"}
    events = upcoming_checks({"events": [issuer, putative, unscoped]}, DAY, "gobardhan")
    assert [r["kind"] for r in events] == ["Officially scheduled checkpoint", "Unconfirmed catalyst date"]
    assert events[0]["date"] != events[0]["source_date"]


def test_live_publisher_context_is_scoped_and_precise_without_model():
    card = company("TEST.NS")
    card["events"] = [{"title": "Scheduled board review", "date": "2026-12-20", "event_date": "2027-01-15",
                       "scheme_id": "gobardhan", "verification": "official_schedule", "url": FILING}]
    rows = {c["symbol"]: c for c in [card, company("OTHER1.NS", 14), company("OTHER2.NS", 16), company("X3.NS", 17)]}
    calls = []
    def lookup(sid, day):
        calls.append((sid, day))
        return [{"scheme_id": "gobardhan", "title": "Example Biogas receives project order",
                 "url": "https://publisher.example/order", "published_at": "2026-12-21T10:00:00+05:30"},
                {"scheme_id": "samudra_manthan", "title": "Example Biogas offshore secret",
                 "url": "https://publisher.example/secret", "published_at": "2026-12-21T10:00:00+05:30"}], [
                 {"status": "OK"}, {"status": "HTTP_403"}]
    reply = answer_question("/research TEST is it undervalued and when should I review?", rows, explicit="TEST",
                            publisher_lookup=lookup, fresh_lookup=lambda _: None, provider=None, now=NOW,
                            scheme={"scheme_id": "gobardhan", "name": "GOBARdhan"})
    assert calls == [("gobardhan", DAY)]
    assert "1/2 feeds responded" in reply
    assert "20.0% below" in reply and "relative valuation" in reply.lower()
    assert "Watchlist sample, not a sector index" in reply
    assert "Scheduled board review" in reply and "not a trade signal" in reply
    assert "receives project order" in reply and "offshore secret" not in reply


def test_model_cannot_insert_unsupported_quantified_valuation():
    fake = SimpleNamespace(generate=lambda **kwargs: SimpleNamespace(
        content='{"answer":{"text":"It is 75% below peers","evidence_ids":[1]}}'))
    assert _synthesize(fake, "valuation", [{"kind": "relative", "text": "20.0% below", "url": FILING}]) is None
