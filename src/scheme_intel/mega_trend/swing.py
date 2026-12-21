"""Evidence for and against a swing thesis; never an order or price signal."""
from __future__ import annotations

from .evidence import canonical_url, clean, source_kind
from .fundamentals import fiscal_date, number


def current_issuer_outlooks(company, today, scope=None):
    """Only currently applicable issuer disclosures and confirmed scope, never historical estimates."""
    seen = set()
    for row in sorted(company.get("guidance") or [], key=lambda row: str(row.get("date") or ""), reverse=True):
        link = canonical_url(row.get("url"))
        disclosed, through = fiscal_date(row.get("date")), fiscal_date(row.get("valid_through"))
        if (not link or source_kind(link) not in {"issuer", "filing"} or row.get("verification") != "issuer_disclosure"
                or row.get("status") != "IN_HORIZON" or not disclosed or not through or not disclosed <= today <= through
                or (scope and row.get("scheme_id") not in {None, "", scope})):
            continue
        key = (row.get("scheme_id"), row.get("metric") or row.get("title"), through)
        if key in seen:
            continue
        seen.add(key)
        yield row


def swing_facts(company, today, valuation, scope=None):
    fund = company.get("fundamentals") or {}
    quarter = next(iter(fund.get("quarterly") or []), {})
    annual = next(iter(fund.get("annual") or []), {})
    old = next(iter((fund.get("annual") or [])[1:]), {})
    quarter_end = fiscal_date(quarter.get("period"))
    year_end, old_end = fiscal_date(annual.get("period")), fiscal_date(old.get("period"))
    favorable, adverse, gaps = [], [], []
    evidence = []
    earnings_improve, margins_improve, cash_improves = False, False, False

    def add(item, value, unit, findings, row):
        text = f"{item} {value:+.2f}{unit}"
        findings.append(text)
        evidence.append({"kind": "Reported swing-thesis factor", "date": row.get("period"),
                         "text": f"{row.get('period')}: {text}.", "url": canonical_url(row.get("source_url"))})

    if quarter_end and 0 <= (today-quarter_end).days <= 150:
        for metric, label in (("revenue", "Revenue YoY"), ("pat", "PAT YoY")):
            growth = number((quarter.get("yoy") or {}).get(metric))
            if growth is None:
                gaps.append(f"{metric.upper()} lacks a comparable YoY growth rate")
            elif growth != 0:
                add(label, growth, "%", favorable if growth > 0 else adverse, quarter)
                earnings_improve |= metric == "pat" and growth > 0
        qoq_pat = number((quarter.get("qoq") or {}).get("pat"))
        if earnings_improve and qoq_pat is not None and qoq_pat < 0:
            add("PAT QoQ (check seasonality)", qoq_pat, "%", adverse, quarter)
        delta = quarter.get("yoy_pp") or {}
        margin_name = "operating_margin_pct" if number(delta.get("operating_margin_pct")) is not None else "ebitda_margin_pct"
        margin = number(delta.get(margin_name))
        if margin is None:
            gaps.append("comparable operating/EBITDA margin trend missing")
        elif margin != 0:
            add("Operating margin YoY" if margin_name.startswith("operating") else "EBITDA margin YoY",
                margin, " pp", favorable if margin > 0 else adverse, quarter)
            margins_improve = margin > 0
    else:
        gaps.append("no sufficiently recent comparable quarter")
    current_fcf, old_fcf = number(annual.get("free_cash_flow")), number(old.get("free_cash_flow"))
    cash_yoy = number((annual.get("yoy") or {}).get("free_cash_flow"))
    break_day = fiscal_date(fund.get("comparability_break"))
    cash_usable = not break_day or (old_end and (old_end-break_day).days >= 365)
    if (year_end and 0 <= (today-year_end).days <= 550 and current_fcf is not None and cash_usable):
        comparable = (old_end and 350 <= (year_end-old_end).days <= 380 and old_fcf is not None
                      and annual.get("basis") == old.get("basis") and
                      (annual.get("source_family") == old.get("source_family") and annual.get("source_family")
                       or not annual.get("source_family") and not old.get("source_family")
                       and annual.get("source_url") == old.get("source_url")))
        target = favorable if current_fcf > 0 else adverse
        add("FY free cash flow", current_fcf / 10_000_000, " cr", target, annual)
        if comparable:
            if cash_yoy is not None and cash_yoy != 0:
                add("FY free cash flow YoY", cash_yoy, "%", favorable if cash_yoy > 0 else adverse, annual)
            elif old_fcf < 0 < current_fcf:
                favorable.append("FY free cash flow turned positive from a negative base")
            elif current_fcf < old_fcf:
                adverse.append("FY free cash flow fell from a non-positive base")
        cash_improves = bool(comparable and current_fcf > 0 and current_fcf > old_fcf)
        if current_fcf <= 0:
            gaps.append("check cash conversion and disclosed capex before attributing weak FCF to reinvestment")
    else:
        gaps.append("recent annual free cash flow comparison unavailable")
    outlooks = list(current_issuer_outlooks(company, today, scope))
    for row in outlooks[:6]:
        title = clean(row.get("title") or row.get("summary"), 170)
        if not title:
            continue
        direction = row.get("direction")
        # A capex plan, segment ramp or bare target does not count as a guidance upgrade.
        if row.get("metric") in {"revenue_growth", "pat_growth", "ebitda_margin", "operating_margin"}:
            if direction == "raised":
                favorable.append("raised outlook: " + clean(title, 105))
            elif direction in {"lowered", "withdrawn"}:
                adverse.append(clean(title, 125))
        evidence.append({"kind": "Management outlook, not realized", "date": row.get("date"),
                         "url": canonical_url(row.get("url")), "text": f"{title} (through {row['valid_through']})."})
    if not outlooks:
        gaps.append("no verified current issuer outlook in memory")

    peer = next((x for x in valuation.get("comparisons", []) if x.get("label") == "same-scope peer median"), {})
    gap = number(peer.get("gap_pct"))
    if gap is not None and abs(gap) >= 15:
        label = "premium" if gap > 0 else "discount"
        adverse.insert(0, f"{abs(gap):.1f}% peer {label}: " + ("continued delivery matters" if gap > 0 else "cheap is not a thesis on its own"))
    if valuation.get("reason") or not valuation.get("comparisons"):
        gaps.append("no reliable relative-valuation comparison")

    support = sum((earnings_improve, margins_improve, cash_improves))
    if support >= 2:
        title = "Operating evidence supports further review, even at a premium" if gap is not None and gap >= 15 else "Operating evidence supports further review"
    elif support == 0 and adverse and quarter_end and not all("peer" in s for s in adverse):
        title = "Wait for better operating evidence; the multiple alone is not a reason"
    else:
        title = "Case is mixed or incomplete; review the next filing"
    summary = title + "."
    if favorable:
        summary += " In favor: " + "; ".join(favorable[:6]) + "."
    if adverse:
        summary += " Against / to verify: " + "; ".join(adverse[:4]) + "."
    if gaps:
        summary += " Missing: " + "; ".join(gaps[:3]) + "."
    summary += " At the next filing, check whether profit and margin gains also show up in cash. Reassess the valuation if they diverge."
    return [{"kind": "Two-sided swing research", "text": summary}, *evidence]

