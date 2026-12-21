"""Provider-neutral as-of financial normalization for Mega Trend research."""
from __future__ import annotations

from datetime import date
from math import isfinite
from statistics import median
from typing import Any


def number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if isfinite(result) else None


def ratio(a: Any, b: Any) -> float | None:
    a, b = number(a), number(b)
    return round(a / b, 4) if a is not None and b is not None and b > 0 else None


def change(new: Any, old: Any) -> float | None:
    value = ratio(new, old)
    return round((value - 1) * 100, 2) if value is not None else None


def fiscal_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def consecutive_quarters(rows: list[dict]) -> bool:
    dates = [fiscal_date(row.get("period")) for row in rows]
    return bool(dates) and all(dates) and all(75 <= (a - b).days <= 108 for a, b in zip(dates, dates[1:]))


def compare_periods(rows: list[dict], keys: tuple[str, ...]) -> list[dict]:
    """Never call a comparison QoQ/YoY when a period was omitted."""
    out = []
    for row in rows:
        current = fiscal_date(row["period"])
        prior = [(current - fiscal_date(r["period"]), r) for r in rows if r["period"] < row["period"]]
        qoq = next((r for diff, r in prior if 75 <= diff.days <= 108), {})
        yoy = next((r for diff, r in prior if 350 <= diff.days <= 380), {})
        out.append({**row, "qoq": {k: change(row.get(k), qoq.get(k)) for k in keys},
                    "yoy": {k: change(row.get(k), yoy.get(k)) for k in keys}})
    return out


def normalize_financials(
    quarterly: list[dict], *, price: float | None, report_date: date, balance: dict | None = None,
    cash: list[dict] | None = None, annual_income: list[dict] | None = None,
) -> dict:
    def published(rows):
        result = {}
        for row in rows or []:
            end = fiscal_date(row.get("period"))
            released = fiscal_date(row.get("published_at"))
            if end and end <= report_date and (not released or released <= report_date):
                result[end.isoformat()] = {**row, "period": end.isoformat()}
        return [result[k] for k in sorted(result, reverse=True)]

    rows = published(quarterly)
    ttm = rows[:4] if len(rows) >= 4 and consecutive_quarters(rows[:4]) else []
    eps = [number(r.get("diluted_eps")) for r in ttm]
    eps_ttm = sum(eps) if len(eps) == 4 and None not in eps else None
    pe = ratio(price, eps_ttm)
    annual = published(annual_income or [])
    # Cash conversion uses identical fiscal periods, never annual cash / quarterly profit.
    cash_row = published(cash or [])
    cash_row = cash_row[0] if cash_row else {}
    same_income = next((r for r in annual if r["period"] == cash_row.get("period")), {})
    cfo, pat = number(cash_row.get("cfo")), number(same_income.get("pat"))
    balance = dict(balance or {})
    bdate = fiscal_date(balance.get("period"))
    if not bdate or bdate > report_date:
        balance = {}
    assets, liabilities = number(balance.get("assets")), number(balance.get("current_liabilities"))
    capital = assets - liabilities if assets is not None and liabilities is not None else None
    equity = number(balance.get("equity"))
    ebit = number(same_income.get("ebit")) if same_income.get("period") == balance.get("period") else None
    profit = pat if same_income.get("period") == balance.get("period") else None
    roce, roe = ratio(ebit, capital), ratio(profit, equity)
    latest = rows[0] if rows else {}
    opm = ratio(latest.get("operating_income"), latest.get("revenue"))
    return {
        "quarterly": compare_periods(rows[:8], ("revenue", "ebitda", "pat", "diluted_eps")),
        "currency": "INR", "quarterly_unit": "INR", "cash_flow_unit": "INR", "ttm_eps": number(eps_ttm), "ttm_period": ttm[0]["period"] if ttm else None,
        "trailing_pe": pe, "industry_pe": None, "peer_median_pe": None,
        "roce": round(roce * 100, 2) if roce is not None else None,
        "roe": round(roe * 100, 2) if roe is not None else None,
        "return_method": "Matched fiscal-year EBIT or PAT divided by closing capital employed or equity",
        "operating_margin": round(opm * 100, 2) if opm is not None else None,
        "cash_flow": {"period": cash_row.get("period"), "cfo": cfo, "pat": pat, "cfo_pat": ratio(cfo, pat),
                      "free_cash_flow": number(cash_row.get("free_cash_flow"))},
        "balance": balance,
    }


def add_comparables(companies: dict[str, dict], min_peers: int = 2) -> None:
    """Use Pharma business models where known; otherwise use reported industry."""
    for key, company in companies.items():
        group = (company.get("pharma_profile") or {}).get("segment")
        industry = company.get("industry")
        valid = []
        as_of = company["market"].get("as_of")
        if (group or industry) and as_of:
            for other_key, other in companies.items():
                pe = number(other["fundamentals"].get("trailing_pe"))
                other_group = (other.get("pharma_profile") or {}).get("segment")
                matches = group == other_group if group else industry == other.get("industry") and not other_group
                if other_key != key and matches and other["market"].get("as_of") == as_of and pe and pe > 0:
                    valid.append({"symbol": other["symbol"], "trailing_pe": pe})
        fund = company["fundamentals"]
        fund["peers"] = valid
        fund["peer_basis"] = f"Tracked {group} peers" if group else "Tracked same-industry peers"
        if len(valid) >= min_peers:
            fair = round(median(p["trailing_pe"] for p in valid), 2)
            fund["peer_median_pe"] = fair
            discount = change(fund.get("trailing_pe"), fair) if fund.get("trailing_pe") is not None else None
            fund["peer_premium_pct"] = discount
            fund["relative_valuation"] = (
                "Below tracked-peer median" if discount is not None and discount <= -15 else
                "Above tracked-peer median" if discount is not None and discount >= 15 else
                "Near tracked-peer median" if discount is not None else "Insufficient data"
            )
        else:
            fund["relative_valuation"] = "Insufficient comparable peers"


def quality_view(symbol: str, fund: dict) -> dict:
    """Use the existing scoring rules on observed metrics only, excluding valuation."""
    from ..intelligence.fundamental_score import FundamentalIntelligenceEngine

    latest = next(iter(fund.get("quarterly", [])), {})
    cash = fund["cash_flow"]
    balance = fund.get("balance", {})
    ebitda_margin = ratio(latest.get("ebitda"), latest.get("revenue"))
    net_margin = ratio(latest.get("pat"), latest.get("revenue"))
    fcf = cash.get("free_cash_flow")
    data = {"period": latest.get("period"), "revenue_growth_yoy": latest.get("yoy", {}).get("revenue"),
            "ebitda_margin": ebitda_margin * 100 if ebitda_margin is not None else None,
            "net_profit_margin": net_margin * 100 if net_margin is not None else None,
            "roce": fund.get("roce"), "roe": fund.get("roe"),
            "debt_to_equity": ratio(balance.get("debt"), balance.get("equity")),
            "cfo_to_pat_ratio": cash.get("cfo_pat"),
            "free_cash_flow_positive": fcf > 0 if fcf is not None else None}
    result = FundamentalIntelligenceEngine().calculate(symbol, data)
    eligible = [item for item in result.components.values() if item.name != "valuation"]
    total = sum(item.weight for item in eligible)
    available = [item for item in eligible if item.data_available and item.score is not None]
    weight = sum(item.weight for item in available)
    coverage = round(weight / total * 100, 1) if total else 0
    score = round(sum(item.weight * item.score for item in available) / weight, 1) if weight and coverage >= 60 else None
    return {"score": score, "coverage_pct": coverage, "period": latest.get("period"), "model": "fundamental quality (valuation excluded)"}


def scenario_bands(price, fund: dict, quality: dict, assumptions: dict) -> dict:
    """Conditional percentage sensitivity from explicit analyst assumptions; no model-made inputs."""
    horizon = number(assumptions.get("horizon_months"))
    pe = fund.get("trailing_pe")
    eps = fund.get("ttm_eps")
    if not price or price <= 0 or not pe or pe <= 0 or not eps or eps <= 0 or not horizon or horizon <= 0:
        return {}
    out = {}
    for name in ("bear", "base", "bull"):
        premise = assumptions.get(name, {})
        growth, requested = number(premise.get("eps_growth_pct")), number(premise.get("pe"))
        if growth is None or growth <= -100 or requested is None or requested <= 0:
            continue
        multiple = requested
        if name == "base":
            score = quality.get("score")
            cash = fund.get("cash_flow", {}).get("cfo_pat")
            allows_rerating = score is not None and score >= 4.5 and cash is not None and cash >= 0.5
            multiple = min(requested, pe * (1.8 if allows_rerating else 1.0))
        pct = change(eps * (1 + growth / 100) * multiple, price)
        out[name] = {"pct_from_observed_price": pct, "eps_growth_pct": growth, "assumed_pe": round(multiple, 2),
                     "horizon_months": horizon, "source": assumptions.get("url"), "as_of": assumptions.get("date")}
    return out
