"""Reuse the established catalyst taxonomy without turning it into a trade signal."""
from __future__ import annotations

from datetime import datetime, time, timezone

from ..catalyst import classify
from ..models import Article
from ..reliability import is_catalyst_stale, is_persistent_catalyst
from .fundamentals import fiscal_date


def company_catalysts(company: dict, recent: list[dict], previous: list[dict], as_of: datetime) -> list[dict]:
    rows = {}
    for entry in [*previous, *recent]:
        stamp = fiscal_date(entry.get("date"))
        link = entry.get("url")
        if not stamp or stamp > as_of.date() or (as_of.date() - stamp).days > 180 or not link:
            continue
        for theme in company["schemes"]:
            sid = theme["id"]
            if entry.get("scheme_id") and entry["scheme_id"] != sid:
                continue
            key = (link, sid)
            if key in rows:
                continue
            article = Article(title=entry["title"], url=link, source=entry.get("source", ""),
                              published_at=datetime.combine(stamp, time.min, timezone.utc),
                              summary=entry.get("summary", ""))
            event = classify(article, [company], scheme_id=sid)
            if not event:
                continue
            persistent = is_persistent_catalyst(event)
            rows[key] = {**entry, "scheme_id": sid, "category": event.catalyst_type, "persistent": persistent,
                         "status": "archived" if is_catalyst_stale(event, reference_time=as_of) else "needs_review"}
    return sorted(rows.values(), key=lambda row: (row["status"] == "needs_review", row["date"]), reverse=True)[:24]
