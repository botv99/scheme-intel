"""
Unit test for the pharma_cdmo data and memory layer.
"""
from __future__ import annotations

from pathlib import Path
import yaml

from scheme_intel.schemes.registry import SchemeRegistry
from scheme_intel.schemes.pharma_cdmo.memory import (
    load_pharma_cdmo_memory,
    get_stocks_by_tier,
    get_excluded_orange_watchlist,
    is_excluded_orange,
    get_yellow_upgrade_blockers,
    get_timeline_for_month,
)

EXPECTED_TIMELINE_MONTHS = [
    "2027-01",
    "2027-02",
    "2027-03",
    "2027-04",
    "2027-05",
    "2027-06",
    "2027-07",
    "2027-08",
    "2027-09",
    "2027-10",
    "2027-11",
    "2028-01",
    "2028-02",
    "2028-03",
]

EXPECTED_ORANGE_EXCLUDED = {
    "Jubilant Pharmova",
    "Cohance Lifesciences",
    "Anupam Rasayan",
    "OneSource Specialty",
    "Piramal Pharma",
    "Dishman Carbogen Amcis",
    "Ind-Swift Laboratories",
}


def test_pharma_cdmo_memory_and_scheme_yaml():
    # 1. Structured memory YAML parses cleanly with exact tier counts
    memory = load_pharma_cdmo_memory()
    assert memory["scheme_id"] == "pharma_cdmo"
    assert memory["display_name"] == "Pharma CDMO, CRDMO & CMO"

    green = get_stocks_by_tier("GREEN", memory)
    yellow = get_stocks_by_tier("YELLOW", memory)
    orange = get_excluded_orange_watchlist(memory)

    assert len(green) == 8
    assert len(yellow) == 6
    assert len(memory["stocks"]) == 14
    assert len(orange) == 7
    assert {entry["name"] for entry in orange} == EXPECTED_ORANGE_EXCLUDED

    # Every active stock uses Yahoo-style .NS ticker and matching screener_id
    for stock in memory["stocks"]:
        assert stock["symbol"].endswith(".NS")
        assert stock["screener_id"] == stock["symbol"].split(".")[0]
        assert not is_excluded_orange(stock["name"], memory)

    # Every YELLOW stock has an explicit non-empty upgrade_blocker
    blockers = get_yellow_upgrade_blockers(memory)
    assert len(blockers) == 6
    for stock in yellow:
        assert stock["symbol"] in blockers
        assert blockers[stock["symbol"]].strip()

    # Orange exclusion helper catches excluded names
    assert is_excluded_orange("Cohance Lifesciences", memory) is True
    assert is_excluded_orange("Anthem Biosciences", memory) is False

    # Trade deals summary contains all 4 agreements
    assert len(memory["trade_deals_summary"]) == 4

    # All timeline months are present with non-empty event lists
    present_months = [entry["month"] for entry in memory["timeline_events"]]
    for month in EXPECTED_TIMELINE_MONTHS:
        assert month in present_months
        entry = get_timeline_for_month(month, memory)
        assert entry is not None and len(entry["events"]) >= 1

    # 2. Scheme YAML matches repo watchlist.yaml schema
    scheme_yaml_path = Path(__file__).resolve().parents[1] / "config" / "pharma_cdmo.yaml"
    with scheme_yaml_path.open("r", encoding="utf-8") as handle:
        scheme_cfg_yaml = yaml.safe_load(handle)
    for key in ("scheme", "settings", "ingestion", "stocks", "excluded_orange_watchlist"):
        assert key in scheme_cfg_yaml
    assert scheme_cfg_yaml["scheme"]["id"] == "pharma_cdmo"
    assert len(scheme_cfg_yaml["stocks"]) == 14
    assert len(scheme_cfg_yaml["excluded_orange_watchlist"]) == 7

    # 3. Central SchemeRegistry exposes pharma_cdmo isolated with 14 active stocks
    registered = SchemeRegistry.get("pharma_cdmo")
    assert registered is not None
    assert registered.name == "Pharma CDMO, CRDMO & CMO"
    assert len(registered.watchlist) == 14
    assert registered.rules["reject_excluded_from_setups"] is True
    assert len(registered.rules["excluded_orange_watchlist"]) == 7
