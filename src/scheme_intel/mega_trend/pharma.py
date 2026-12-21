"""CDMO research lenses. Prior research notes are never treated as live metrics."""
from __future__ import annotations

import re

from .fundamentals import number

SCHEME_ID = "pharma_cdmo"
NOTE_SOURCE = "https://github.com/botv99/scheme-intel/blob/main/config/memory/pharma_cdmo_memory.yaml"


def _split_modalities(detail: str) -> tuple[list[str], list[str]]:
    groups = {"E": [], "B": []}
    for part in detail.split(";"):
        match = re.fullmatch(r"\s*\d+\s*([EB])\s*:\s*(.+?)\s*", part, re.I)
        if match:
            groups[match[1].upper()].extend(value.strip() for value in match[2].split(",") if value.strip())
    # If a legacy note repeats a modality, earning revenue takes precedence.
    earning = list(dict.fromkeys(groups["E"]))
    return earning, [item for item in dict.fromkeys(groups["B"]) if item.casefold() not in {v.casefold() for v in earning}]


def profile_from_memory(stock: dict, as_of: str | None) -> dict:
    segment = str(stock.get("segment") or "").upper()
    if segment not in {"CRDMO", "CDMO", "CMO"}:
        return {}
    detail = str(stock.get("niches_detail") or "").strip()
    earning, building = _split_modalities(detail)
    guidance = str(stock.get("guidance") or "").strip()
    watch = str(stock.get("upgrade_blocker") or "").strip()
    return {
        "scheme_id": SCHEME_ID, "segment": segment, "source": NOTE_SOURCE, "updated_on": as_of,
        "classification": "prior_research_note_not_issuer_verified", "earning_modalities": earning,
        "building_modalities": building, "capability_note": detail if not (earning or building) else "",
        "historical_guidance_note": guidance if guidance.casefold() not in {"", "n/a", "none"} else "",
        "watch_condition": watch,
    }


def ownership_flags(shareholding: list[dict]) -> list[dict]:
    if not shareholding:
        return []
    row = shareholding[0]
    flags = []
    pledge = number(row.get("pledge_pct"))
    promoter_delta = number((row.get("qoq_pp") or {}).get("promoter_pct"))
    if pledge is not None and 30 <= pledge <= 100:
        flags.append({"kind": "Elevated promoter pledge", "value": pledge, "unit": "% of promoter holdings"})
    if promoter_delta is not None and promoter_delta <= -3:
        flags.append({"kind": "Promoter holding fell QoQ; reason not inferred", "value": promoter_delta, "unit": "pp"})
    return [{**flag, "date": row.get("date"), "url": row.get("url")} for flag in flags]
