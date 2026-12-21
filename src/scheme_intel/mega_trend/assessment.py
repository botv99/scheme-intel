"""Compute research judgments from dated observations, not model guesses."""
from __future__ import annotations

import re
from datetime import date
from statistics import median

from .evidence import canonical_url, clean, source_kind
from .fundamentals import change, fiscal_date, has_current_exposure, number
from .swing import current_issuer_outlooks, swing_facts

LABELS = {"1d": "1 session", "1m": "21 sessions", "3m": "63 sessions"}
NIFTY = "https://www.niftyindices.com/indices/equity/broad-based-indices/NIFTY-50"


def market_is_current(market, today):
    date = fiscal_date(market.get("as_of"))
    return date and market.get("status") == "AVAILABLE" and 0 <= (today-date).days <= 4


def watchlist_pulse(companies, today, exclude=None):
    """Compare only stocks with identical start/end trading sessions."""
    rows = [c for c in companies.values() if c.get("symbol") != exclude and has_current_exposure(c)]
    markets = [c.get("market") or {} for c in rows]
    current = [m for m in markets if market_is_current(m, today)]
    if not current:
        return {}
    day = max(m["as_of"] for m in current)
    output = {}
    for key in LABELS:
        groups = {}
        for m in current:
            window = (m.get("comparable_windows") or {}).get(key) or {}
            start = fiscal_date(window.get("start"))
            end = fiscal_date(day)
            value = number(window.get("stock_pct"))
            benchmark = number(window.get("benchmark_pct"))
            if (m["as_of"] != day or not start or start >= end or value is None or benchmark is None):
                continue
            groups.setdefault((start.isoformat(), benchmark), []).append(value)
        if not groups:
            continue
        (start, benchmark), values = max(groups.items(), key=lambda entry: (len(entry[1]), entry[0][0]))
        if len(values) < 3 or len(values)*2 < len(rows):
            continue
        central = median(values)
        output[key] = {"start": start, "end": day, "member_count": len(values), "total": len(rows),
                       "median_pct": round(central, 2), "benchmark_pct": benchmark,
                       "relative_pp": round(central - benchmark, 2), "advancers": sum(v > 0 for v in values)}
    return output


def valuation_context(company, today, companies=None):
    fund = company.get("fundamentals") or {}
    market = company.get("market") or {}
    pe, eps = number(fund.get("trailing_pe")), number(fund.get("ttm_eps"))
    ttm = fiscal_date(fund.get("ttm_period"))
    base = {"as_of": market.get("as_of"), "ttm_period": fund.get("ttm_period")}
    if fund.get("comparability_warning") and not pe:
        return {**base, "reason": str(fund["comparability_warning"])}
    if eps is not None and eps <= 0:
        return {**base, "reason": "TTM earnings are zero or negative; P/E is not a meaningful yardstick."}
    if not market_is_current(market, today) or not ttm or not 0 <= (today-ttm).days <= 185 or not pe or pe <= 0:
        return {**base, "reason": "A current price and sufficiently recent positive TTM earnings were not both available."}
    result = {**base, "pe": pe, "comparisons": []}
    peer = number(fund.get("peer_median_pe"))
    count = len(fund.get("peers") or [])
    if companies is not None:
        allowed = {row.get("symbol") for row in fund.get("peers") or []}
        comparables = []
        for other in companies.values():
            if other.get("symbol") not in allowed or other.get("symbol") == company.get("symbol"):
                continue
            other_market, other_fund = other.get("market") or {}, other.get("fundamentals") or {}
            other_pe, other_ttm = number(other_fund.get("trailing_pe")), fiscal_date(other_fund.get("ttm_period"))
            if (other_market.get("as_of") == market.get("as_of") and market_is_current(other_market, today)
                    and other_ttm and abs((other_ttm-ttm).days) <= 108 and 0 <= (today-other_ttm).days <= 185
                    and other_pe and other_pe > 0):
                comparables.append(other_pe)
        count = len(comparables)
        peer = median(comparables) if comparables else None
    if peer and peer > 0 and count >= 2:
        result["comparisons"].append({"label": "same-scope peer median", "multiple": peer,
                                      "gap_pct": change(pe, peer), "count": count})
    own = number(fund.get("observed_pe_median"))
    own_count = number(fund.get("observed_pe_count"))
    if own and own > 0 and own_count is not None and own_count >= 5:
        result["comparisons"].append({"label": "own observed P/E median", "multiple": own,
                                      "gap_pct": change(pe, own), "count": int(own_count)})
    fund_quality = company.get("quality") or {}
    quality = number(fund_quality.get("score"))
    latest = next(iter(fund.get("quarterly") or []), {})
    yoy = latest.get("yoy") or {}
    profit_growth = number(yoy.get("pat"))
    cash = number((fund.get("cash_flow") or {}).get("cfo_pat"))
    cues = []
    if profit_growth is not None and profit_growth < 0:
        cues.append("latest comparable PAT fell YoY")
    if cash is not None and cash < .7:
        cues.append("last matched FY CFO/PAT was below 0.70×")
    if quality is None:
        cues.append("quality coverage is insufficient")
    elif quality < 5:
        cues.append("business quality score is below 5/10")
    result["cautions"] = cues
    return result


def _official_link(value):
    url = canonical_url(value)
    if not url or source_kind(url) not in {"issuer", "filing", "government", "regulator"}:
        return ""
    return url if url.split("://",1)[1].partition("/")[2].strip("/") else ""


_MEETING_DATE = re.compile(r"\b(?:on|for)\s+(?:(20\d{2})-(\d{2})-(\d{2})|(\d{1,2})[./-](\d{1,2})[./-](20\d{2}))\b", re.I)


def exchange_calendar(issuer_evidence, today):
    """Extract a date only from an expressly dated board-meeting exchange headline."""
    result = []
    for row in issuer_evidence or []:
        title = clean(row.get("title"), 180)
        link = canonical_url(row.get("url"))
        published = fiscal_date(row.get("date"))
        if (not link or source_kind(link) != "filing" or row.get("match_reason") != "exchange issuer symbol"
                or not published or published > today or not re.search(r"\bboard meeting\b", title, re.I)
                or re.search(r"\b(?:cancel\w*|postpon\w*|reschedul\w*|outcome|held|adjourn\w*)\b", title, re.I)):
            continue
        matches = list(_MEETING_DATE.finditer(title))
        if len(matches) != 1:
            continue
        y, m, d, dd, mm, yy = matches[0].groups()
        try:
            scheduled = date(int(y or yy), int(m or mm), int(d or dd))
        except ValueError:
            continue
        if 0 <= (scheduled-today).days <= 90:
            result.append({"date": published.isoformat(), "event_date": scheduled.isoformat(), "title": title,
                           "scheme_id": row.get("scheme_id"), "url": link, "verification": "official_schedule"})
    return result


def upcoming_checks(company, today, scheme_id=None):
    """An evidence date is not an event date. Treat unconfirmed dates as leads."""
    result = []
    seen = set()
    for event in company.get("events") or []:
        if not isinstance(event, dict) or (scheme_id and event.get("scheme_id") not in {None, "", scheme_id}):
            continue
        published = fiscal_date(event.get("date"))
        when = fiscal_date(event.get("event_date"))
        link = canonical_url(event.get("url"))
        title = clean(event.get("title") or event.get("summary"), 145)
        if (not published or published > today or not when or (when-today).days < 0 or
                (when-today).days > 90 or not link or not title or (when, link) in seen):
            continue
        seen.add((when, link))
        confirmed = bool(_official_link(link) and event.get("verification") == "official_schedule")
        result.append({"kind": "Officially scheduled checkpoint" if confirmed else "Unconfirmed catalyst date",
                       "date": when.isoformat(), "source_date": published.isoformat(), "url": link,
                       "text": title, "official": confirmed})
    return sorted(result, key=lambda r: (not r["official"], r["date"]))[:6]


def pulse_fact(companies, today, exclude=None):
    windows = watchlist_pulse(companies, today, exclude)
    if not windows:
        return {"kind": "Watchlist performance", "text": "Not enough same-session stocks to measure the watchlist against Nifty 50."}
    parts = [f"{LABELS[k]} through {w['end']}: median {w['median_pct']:+.2f}%, "
             f"{w['relative_pp']:+.2f} pp vs Nifty 50; {w['advancers']} rose ({w['member_count']}/{w['total']} covered)"
             for k, w in windows.items()]
    return {"kind": "Watchlist performance", "text": "; ".join(parts) + ". Watchlist sample, not a sector index.",
            "url": NIFTY}


def assessment_facts(company, companies, today, scheme_id=None):
    result, checks = [], upcoming_checks(company, today, scheme_id)
    view = valuation_context(company, today, companies)
    if view.get("reason"):
        text = view["reason"]
    elif not view["comparisons"]:
        text = f"{view['pe']:.2f}× trailing P/E; comparable peer and own-history benchmarks are insufficient."
    else:
        comparisons = []
        for item in view["comparisons"]:
            signed = item["gap_pct"]
            label = f"{abs(signed):.1f}% {'below' if signed < 0 else 'above'}" if signed else "in line with"
            comparisons.append(f"{label} the {item['multiple']:.2f}× {item['label']} (n={item['count']})")
        text = f"{view['pe']:.2f}× trailing P/E: " + "; ".join(comparisons) + ". Relative valuation, not intrinsic fair value."
    if view.get("cautions"):
        text += " Check " + "; ".join(view["cautions"]) + "."
    result.append({"kind": "Valuation assessment", "date": view.get("as_of"), "text": text})
    result.append(pulse_fact(companies, today, exclude=company.get("symbol")))
    market = company.get("market") or {}
    if market_is_current(market, today) and number(market.get("relative_change_pp")) is not None:
        move, volume = market["relative_change_pp"], number(market.get("volume_ratio"))
        if abs(move) >= 2:
            result.append({"kind": "Unexplained relative move", "date": market.get("as_of"),
                           "text": f"{move:+.2f} pp vs Nifty 50" + (f" on {volume:.2f}× usual volume" if volume is not None else "")
                           + ". Check dated filings before attributing the move to a headline."})
    official = next((event for event in checks if event["official"]), None)
    if official:
        days = (fiscal_date(official["date"])-today).days
        horizon = "0–30 days" if days <= 30 else "31–90 days"
        result.append({"kind": "Review trigger, not a trade signal", "date": official["date"], "url": official["url"],
                       "text": f"{horizon}: check for schedule revisions; revisit after {official['text']} and compare results and guidance with the prior thesis."})
    else:
        result.append({"kind": "Review trigger, not a trade signal", "text":
                       "No officially scheduled checkpoint in the next 90 days was verified. Reassess after the next dated earnings, guidance or material filing."})
    result.extend(checks)
    for row in current_issuer_outlooks(company, today, scheme_id):
        if row.get("metric") not in {"milestone", "policy_milestone"}:
            continue
        title = clean(row.get("title") or row.get("summary"), 145)
        window = clean(row.get("window"), 40)
        if title and window:
            result.append({"kind": "Issuer milestone window, not a fixed date", "date": row["date"],
                           "url": canonical_url(row["url"]), "text": f"{window}: {title}"})
    result.extend(swing_facts(company, today, view, scheme_id))
    return result
