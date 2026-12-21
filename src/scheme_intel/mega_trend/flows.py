"""Public delivery observations and quarterly shareholding (not daily stock-level flows)."""
from __future__ import annotations

import csv
import io
from datetime import datetime

import requests
from bs4 import BeautifulSoup

from .fundamentals import number


def parse_delivery(text: str, session: str, source: str) -> dict[str, dict]:
    out = {}
    for raw in csv.DictReader(io.StringIO(text)):
        row = {str(k).strip().upper(): str(v or "").strip() for k, v in raw.items() if k is not None}
        sym, series = row.get("SYMBOL"), row.get("SERIES")
        pct = number(row.get("DELIV_PER"))
        if sym and series == "EQ" and pct is not None and 0 <= pct <= 100:
            out[sym + ".NS"] = {"date": session, "delivery_pct": pct, "url": source}
    return out


def parse_shareholding(html: str, source: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    section = soup.select_one("#shareholding table")
    if section is None:
        return []
    header = section.select_one("thead tr")
    if not header:
        return []
    dates = []
    for cell in header.find_all(["th", "td"])[1:]:
        try:
            dates.append(datetime.strptime(cell.get_text(" ", strip=True), "%b %Y"))
        except ValueError:
            dates.append(None)
    data = [{} for _ in dates]
    labels = {"promoters": "promoter_pct", "fiis": "fii_pct", "fpis": "fii_pct", "diis": "dii_pct"}
    for tr in section.select("tbody tr"):
        cells = tr.find_all(["td", "th"], recursive=False)
        if not cells:
            continue
        label = cells[0].get_text(" ", strip=True).strip(" +-").casefold()
        field = labels.get(label)
        if not field:
            continue
        for i, cell in enumerate(cells[1:len(dates)+1]):
            value = number(cell.get_text(" ", strip=True).strip("%"))
            if value is not None and 0 <= value <= 100:
                data[i][field] = value
    # Published column is the month, not the date on which the filing became public.
    from calendar import monthrange
    return [{**row, "date": d.replace(day=monthrange(d.year, d.month)[1]).date().isoformat(), "url": source}
            for row, d in zip(data, dates) if row and d is not None]


def delivery_for_sessions(sessions: list[str]) -> dict[str, dict]:
    rows = {}
    for session in sorted(set(sessions), reverse=True)[:3]:
        try:
            stamp = datetime.fromisoformat(session).strftime("%d%m%Y")
            source = f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{stamp}.csv"
            response = requests.get(source, timeout=8)
            response.raise_for_status()
            for symbol, row in parse_delivery(response.text, session, source).items():
                rows.setdefault(symbol, row)
        except (ValueError, requests.RequestException):
            continue
    return rows


def fetch_quarterly_holdings(screener_id: str) -> list[dict]:
    import re
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,30}", screener_id):
        return []
    source = f"https://www.screener.in/company/{screener_id}/consolidated/"
    try:
        response = requests.get(source, timeout=6)
        response.raise_for_status()
        return parse_shareholding(response.text, source + "#shareholding")
    except requests.RequestException:
        # Missing or blocked feeds are not bypassed or silently inferred.
        return []
