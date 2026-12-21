"""Bounded, per-ticker financial memory; facts carry source and observation dates."""
from __future__ import annotations

import re
from datetime import date

from .evidence import canonical_url, clean, source_kind
from .fundamentals import fiscal_date, number

_LIMITS = {"quarterly": 16, "annual": 8, "cash": 8, "balances": 8}
_FIELDS = {
    "quarterly": ("revenue", "ebitda", "pat", "diluted_eps", "ebit", "operating_income",
                  "gross_profit", "interest_expense", "tax", "depreciation"),
    "cash": ("cfo", "free_cash_flow", "capex"),
    "balances": ("assets", "current_liabilities", "current_assets", "equity", "debt", "cash",
                 "working_capital", "receivables", "inventory"),
}
_FIELDS["annual"] = _FIELDS["quarterly"]
HOLDING_FIELDS = ("promoter_pct", "fii_pct", "dii_pct", "mutual_fund_pct", "pledge_pct")
LENSES = {
    "gobardhan": ("CBG capacity commissioned vs announced", "Feedstock, utilisation and offtake",
                  "EPC / project execution and order book", "Policy eligibility vs awarded support"),
    "samudra_manthan": ("Block award vs bid", "Exploration, discovery and production milestones",
                        "Offshore orders or vessel utilisation", "Capex and commodity exposure"),
    "pharma_cdmo": ("CRDMO/CDMO/CMO mix", "Revenue-generating vs developing niches",
                    "Capacity, utilisation and customer concentration", "Inspections and documented regulatory status"),
}


def statement_memory(symbol: str, source: dict, previous: dict, inputs: dict, today: date) -> dict:
    """Carry vendor observations across outages; never mix another ticker into this record."""
    prior = previous if previous.get("symbol") == symbol else {}
    current_reference = source.get("source") or {}
    grouped = {}
    fetched_quarters = set()
    for kind, limit in _LIMITS.items():
        found = {}
        value = source.get(kind) or ([source["balance"]] if kind == "balances" and source.get("balance") else [])
        # Distinguish a live market-data observation from an explicitly sourced import.
        waves = ((prior.get(kind) or [], "prior"), (inputs.get(kind) or [], "import"), (value, "current"))
        for records, origin in waves:
            for raw in records if isinstance(records, list) else []:
                if not isinstance(raw, dict):
                    continue
                if raw.get("symbol") and str(raw["symbol"]).upper() != symbol:
                    continue
                period = fiscal_date(raw.get("period"))
                reported = fiscal_date(raw.get("published_at"))
                observed = fiscal_date(raw.get("observed_on")) if origin == "prior" else today
                raw_link = raw.get("source_url") or (current_reference.get("url") if origin == "current" else None)
                link = canonical_url(raw_link)
                if (not period or not observed or period > observed or observed > today or
                        (reported and reported > observed) or (origin == "import" and (not reported or not link))):
                    continue
                numbers = {key: n for key in _FIELDS[kind] if (n := number(raw.get(key))) is not None}
                if not numbers:
                    continue
                key = period.isoformat()
                if kind == "quarterly" and origin == "current":
                    fetched_quarters.add(key)
                old = found.get(key)
                basis = clean(raw.get("basis"), 50) or ("source_unspecified" if origin == "current" else "unspecified")
                # An explicit source family lets distinct filing links share an accounting method.
                # Never assign a compatible family automatically to an imported record.
                family = clean(raw.get("source_family"), 70) if origin != "current" else ""
                timestamps = raw.get("field_observed_on") if origin == "prior" and isinstance(raw.get("field_observed_on"), dict) else None
                field_days = {k: (parsed.isoformat() if timestamps and
                             (parsed := fiscal_date(timestamps.get(k))) and period <= parsed <= today
                             else observed.isoformat()) for k in numbers}
                new = {"period": key, **numbers, "observed_on": observed.isoformat(), "basis": basis}
                new["field_observed_on"] = field_days
                if family:
                    new["source_family"] = family
                if reported:
                    new["published_at"] = reported.isoformat()
                if link:
                    new["source_url"] = link
                if old:
                    # A same-period sparse refresh must not erase known fields. Only
                    # merge within the same provider link and statement basis.
                    if old.get("source_url") == new.get("source_url") and old.get("basis") == basis:
                        old_dates = old.get("field_observed_on") or {}
                        for k in numbers:
                            if old.get(k) == numbers[k] and old_dates.get(k):
                                field_days[k] = old_dates[k]
                        new = {**old, **new, "field_observed_on": {**old_dates, **field_days}}
                        new["observed_on"] = min(old["observed_on"], new["observed_on"])
                    elif origin == "current" and len(numbers) <= sum(k in old for k in _FIELDS[kind]):
                        continue
                found[key] = new
        grouped[kind] = [found[p] for p in sorted(found, reverse=True)[:limit]]
    latest = next(iter(grouped["quarterly"]), {})
    status = ("REFRESHED" if latest.get("period") in fetched_quarters and not source.get("failures")
              else "RETAINED_OR_IMPORTED" if latest else "UNAVAILABLE")
    return {"version": 1, "symbol": symbol, "status": status, **grouped}


def lift_legacy_memory(company: dict, generated_at) -> dict:
    """Seed the first upgraded snapshot from the ticker's own existing v2 results."""
    day = fiscal_date(generated_at)
    symbol = company.get("symbol")
    fundamentals = company.get("fundamentals") or {}
    if not (symbol and day and fundamentals.get("currency") == "INR" and fundamentals.get("quarterly_unit") == "INR"):
        return {}
    reference = next((canonical_url(r.get("url")) for r in company.get("sources", [])
                      if isinstance(r, dict) and canonical_url(r.get("url"))), "")
    if not reference:
        return {}
    def lift(rows):
        return [{**r, "observed_on": day.isoformat(), "source_url": reference, "basis": "source_unspecified"}
                for r in rows if isinstance(r, dict)]
    cash = fundamentals.get("cash_flow") or {}
    balance = fundamentals.get("balance") or {}
    return {"symbol": symbol, "quarterly": lift(fundamentals.get("quarterly", [])),
            "annual": lift(fundamentals.get("annual", [])), "cash": lift([cash]), "balances": lift([balance])}


def holding_memory(previous, fetched, imported, today: date) -> list[dict]:
    """Retain dated positions; calculate changes in percentage points, not flows."""
    by_date = {}
    for raw in [*(previous or []), *(imported or []), *(fetched or [])]:
        if not isinstance(raw, dict):
            continue
        day, link = fiscal_date(raw.get("date")), canonical_url(raw.get("url"))
        values = {k: v for k in HOLDING_FIELDS if (v := number(raw.get(k))) is not None and 0 <= v <= 100}
        if not day or day > today or not link or not values:
            continue
        key = day.isoformat()
        old = by_date.get(key, {})
        fields = {k: old[k] for k in HOLDING_FIELDS if old.get("url") == link and k in old}
        by_date[key] = {"date": key, "url": link, **fields, **values}
    rows = [by_date[k] for k in sorted(by_date, reverse=True)[:12]]
    for row in rows:
        day = fiscal_date(row["date"])
        for label, low, high in (("qoq_pp", 75, 108), ("yoy_pp", 350, 380)):
            previous_row = next((other for other in rows if low <= (day-fiscal_date(other["date"])).days <= high), {})
            row[label] = {k: round(row[k]-previous_row[k], 2) for k in HOLDING_FIELDS if k in row and k in previous_row}
    return rows


_GUIDANCE = re.compile(r"\b(?:guidance|outlook|earnings call|investor presentation)\b", re.I)

def disclosure_memory(events, previous, memberships, today):
    """Keep candidate links, not inferred management targets; news rolls off separately."""
    rows = {}
    for row in [*(previous or []), *(events or [])]:
        if not isinstance(row, dict) or row.get("scheme_id") not in memberships or row.get("relevance") != "issuer_named":
            continue
        link = canonical_url(row.get("url"))
        day = fiscal_date(row.get("date"))
        title = clean(row.get("title"), 180)
        if not (link and day and 0 <= (today-day).days <= 365 and _GUIDANCE.search(title)):
            continue
        if source_kind(link) not in {"issuer", "filing"}:
            continue
        rows[(row["scheme_id"], link)] = {**row, "url": link, "date": day.isoformat(), "title": title}
    return sorted(rows.values(), key=lambda r: r["date"], reverse=True)[:24]


def sector_metric_memory(previous, inputs, memberships, today):
    """Store only dated, linked, scheme-scoped observations and label plans separately."""
    rows = {}
    for row in [*(previous or []), *(inputs or [])]:
        if not isinstance(row, dict) or row.get("scheme_id") not in memberships:
            continue
        name, unit, stat = clean(row.get("metric"), 100), clean(row.get("unit"), 40), row.get("status")
        stamp, link, value = fiscal_date(row.get("date")), canonical_url(row.get("url")), number(row.get("value"))
        if not (name and unit and stat in {"reported", "announced_not_realized"} and stamp and stamp <= today and link
                and value is not None):
            continue
        key = (row["scheme_id"], name.casefold(), stamp.isoformat())
        rows[key] = {"scheme_id": row["scheme_id"], "metric": name, "value": value, "unit": unit, "status": stat,
                     "date": stamp.isoformat(), "url": link}
    result = sorted(rows.values(), key=lambda r: r["date"], reverse=True)
    return [row for sid in sorted(memberships) for row in [r for r in result if r["scheme_id"] == sid][:12]]
