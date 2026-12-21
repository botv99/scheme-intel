from datetime import datetime, timezone

from scheme_intel.delivery.query_engine import wants_live_research
from scheme_intel.mega_trend.analyst import answer_question


def test_only_explicit_freshness_requests_fetch_publishers():
    assert wants_live_research("/research TEST refresh news")
    assert wants_live_research("/research TEST search the web")
    assert not wants_live_research("/research TEST latest quarter and guidance")
    assert not wants_live_research("/research TEST compare with peer")
    assert not wants_live_research("/research TEST without searching; do not refresh news")


def test_memory_only_does_not_call_company_or_sector_publisher():
    calls = []
    def network(*args):
        calls.append(args)
        raise AssertionError("must not fetch")
    row = {"symbol": "TEST.NS", "name": "Test", "schemes": [{"id": "pharma_cdmo", "name": "Pharma CDMO"}],
           "market": {}, "fundamentals": {}, "news_status": "STALE"}
    reply = answer_question("/research TEST outlook", {"TEST.NS": row}, explicit="TEST", provider=None,
                            scheme={"scheme_id": "pharma_cdmo", "name": "Pharma CDMO"},
                            fresh_lookup=network, publisher_lookup=network, allow_live_lookup=False,
                            now=datetime(2026, 12, 21, tzinfo=timezone.utc))
    assert not calls
    assert "Using saved company research" in reply
    assert "stored intake stale" in reply
