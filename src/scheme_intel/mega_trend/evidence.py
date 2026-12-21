"""Evidence routing shared by ingestion snapshots and question-time news.

A scraped article is a lead. Scope, issuer identity and provenance are
independent fields; a source hint alone does not make a story company news.
"""
from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

INDIA_TIME = ZoneInfo("Asia/Kolkata")
COMPANY_NEWS_DAYS = 7
POLICY_NEWS_DAYS = 30
_AMBIGUOUS = {
    "oil", "ioc", "ril", "gas", "ong", "ant", "anthem", "reliance", "jet", "praj", "stock", "india",
    "samudra", "energy", "power", "gland", "organic", "navin", "wind", "bio", "divi", "government",
}
_LEGAL = re.compile(r"(?:\s+(?:india|limited|ltd|international|inc|plc|pvt|co))+$")
_TRACK = re.compile(r"^(?:utm_.+|gclid|fbclid|mc_cid|mc_eid|ref_src)$", re.I)
_EVENT_CONTEXT = re.compile(r"\b(?:earnings?|results?|shares?|shareholding|filings?|quarter|ebitda|pat|margin|capex|dividend|order|contract|acquisit\w*|guidance|price)\b", re.I)
_TAG = re.compile(r"<[^>]{1,100}>")
_OFFICIAL_HOSTS = {
    "filing": ("nseindia.com", "nseindia.in", "bseindia.com", "sebi.gov.in"),
    "regulator": ("fda.gov", "federalregister.gov", "ema.europa.eu", "cdsco.gov.in", "dgtr.gov.in", "dghindia.gov.in"),
    "government": ("pib.gov.in", "pmindia.gov.in", "eprocure.gov.in", "mnre.gov.in", "jalshakti-ddws.gov.in",
                   "gobardhan.co.in", "sbm.gov.in", "pharmaceuticals.gov.in", "commerce.gov.in", "mopng.gov.in"),
    "issuer": ("ongcindia.com", "oil-india.com", "ril.com", "vedantalimited.com", "trualtbioenergy.com",
               "gailonline.com", "iocl.com", "praj.net", "ionexchangeglobal.com", "wabag.com",
               "senorespharma.com", "neulandlabs.com", "akums.in", "glandpharma.com", "windlas.com"),
}
_THEME_TERMS = {
    "gobardhan": ("gobardhan", "compressed biogas", "bio cng", "satat", "biogas blending", "fermented organic manure",
                  "gobar dhan", "compressed bio gas"),
    "samudra_manthan": ("samudra manthan", "deepwater exploration", "offshore exploration", "oalp",
                        "open acreage licensing", "offshore licensing", "offshore drilling"),
    "pharma_cdmo": ("pharma cdmo", "pharmaceutical contract manufacturing", "biosecure", "bulk drug pli",
                    "bulk drug parks", "pharma section 232", "pharmaceutical tariffs", "drug intermediates",
                    "key starting materials", "pharma trade deal", "generic drug tariffs"),
}
# Dedicated headline vocabulary for sector reports, not a claim of policy impact.
_SECTOR_NEWS_TERMS = {
    "gobardhan": ("biogas", "biomethane", "bio cng", "renewable natural gas", "anaerobic digestion",
                  "bio lng", "biolng", "cbg blending", "cbg plants", "cbg plant", "cbg capacity",
                  "cbg projects", "cbg project", "cbg policy", "cbg production", "satat"),
    "samudra_manthan": ("deepwater", "deep water", "ultradeepwater", "ultra deepwater", "offshore oil",
                        "offshore gas", "offshore drilling", "offshore exploration", "offshore oilfield",
                        "offshore gas field", "offshore oil field", "offshore licensing"),
    "pharma_cdmo": ("cdmo", "crdmo", "contract development and manufacturing", "contract drug manufacturing",
                    "drug manufacturing", "pharmaceutical manufacturing", "drug supply chain",
                    "drug manufacturing facility", "active pharmaceutical ingredients", "api manufacturing", "api plant",
                    "bulk drugs", "peptide manufacturing", "drug substance manufacturing",
                    "sterile manufacturing", "manufacturing site inspection", "drug manufacturing inspection",
                    "good manufacturing practice", "manufacturing licences", "manufacturing licenses"),
}
_TRUST = {"filing": 0, "issuer": 1, "regulator": 2, "government": 3, "editorial": 4, "aggregator": 5}
_POLICY_CONFLICT = frozenset({"markets", "news", "company", "stock", "growth", "india", "policy", "scheme", "price"})


def clean(value, cap: int = 600) -> str:
    if not isinstance(value, str):
        return ""
    text = _TAG.sub(" ", html.unescape(value))
    text = "".join(c if c.isprintable() else " " for c in unicodedata.normalize("NFKC", text))
    return " ".join(text.split())[:cap]


def normal(text: str) -> str:
    # Preserve the token boundary without treating punctuation as a substring.
    text = re.sub(r"['’]", "", unicodedata.normalize("NFKC", str(text)).casefold())
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


def contains(haystack: str, term: str) -> bool:
    return bool(term and f" {term} " in f" {haystack} ")


def sector_news_cue(scheme_id: str, title: str) -> str | None:
    headline = normal(title)
    terms = (*_THEME_TERMS.get(scheme_id, ()), *_SECTOR_NEWS_TERMS.get(scheme_id, ()))
    return next((term for term in terms if contains(headline, normal(term))), None)


def canonical_url(value) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= 900 or any(c.isspace() for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not host or "." not in host or parsed.username or parsed.password or parsed.port not in {None, 443}:
            return ""
        parts = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=40) if not _TRACK.fullmatch(k)]
        return urlunsplit(("https", host, parsed.path or "/", urlencode(parts, doseq=True), ""))
    except (ValueError, UnicodeError):
        return ""


def source_kind(link: str) -> str:
    host = urlsplit(link).hostname or ""
    for kind, hosts in _OFFICIAL_HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return kind
    return "aggregator" if host == "news.google.com" else "editorial"


def published_date(value) -> tuple[date, str] | None:
    if not isinstance(value, str):
        return None
    try:
        if len(value) == 10:
            when = date.fromisoformat(value)
            return when, when.isoformat()
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=INDIA_TIME)
        return dt.astimezone(INDIA_TIME).date(), dt.isoformat()
    except (TypeError, ValueError):
        return None


def _distinct_name(name: str) -> bool:
    return len(name) >= 7 and name not in _AMBIGUOUS and (len(name.split()) > 1 or len(name) >= 9)


def _name_candidates(stock, sector_context: bool = False) -> set[str]:
    full = normal(stock.name)
    names = {full, _LEGAL.sub("", full).strip()}
    names |= {normal(alias) for alias in stock.aliases}
    return {name for name in names if _distinct_name(name) or (
        sector_context and len(name) >= 5 and name not in _AMBIGUOUS
    )}


def _exact_symbol(raw: str, symbol: str) -> bool:
    val = str(raw or "").upper().strip()
    expected = str(symbol).upper().strip()
    if not val or not expected:
        return False
    return val == expected or ("." not in val and val == expected.split(".")[0])


def _issuer_match(item, stock, *, kind: str, headline: str, sector_context: bool) -> str | None:
    # Only an exchange URL may confer identifier authority. Scraper/media
    # matched_stocks values are not trusted evidence on their own.
    if kind == "filing" and _exact_symbol(item.get("issuer_symbol") or item.get("symbol", ""), stock.symbol):
        return "exchange issuer symbol"
    if any(contains(headline, term) for term in _name_candidates(stock, sector_context)):
        return "distinctive issuer name in headline"
    ticker = stock.symbol.upper().split(".")[0]
    original = str(item.get("title") or item.get("headline") or "")
    if len(ticker) >= 4 and normal(ticker) not in _AMBIGUOUS and _EVENT_CONTEXT.search(original):
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(ticker) + r"(?![A-Za-z0-9])", original):
            return "exact uppercase ticker with company-event context"
    return None


def _policy_terms(scheme) -> tuple[str, ...]:
    configured = (scheme.rules or {}).get("evidence", {}) if isinstance(scheme.rules, dict) else {}
    extras = configured.get("policy_terms", []) if isinstance(configured, dict) else []
    if not isinstance(extras, list):
        extras = []
    vals = [*_THEME_TERMS.get(scheme.id, ()), scheme.id.replace("_", " "), *extras]
    return tuple(dict.fromkeys(n for v in vals if isinstance(v, str) and (n := normal(v)) and n not in _POLICY_CONFLICT and len(n) >= 4))


def attribute(items, schemes, today: date) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """Produce issuer records keyed by symbol and separate theme-level policy records."""
    scheme_list = [s for s in schemes if s.enabled]
    companies: dict[str, list[dict]] = defaultdict(list)
    policies: dict[str, list[dict]] = defaultdict(list)
    accepted_ids = {s.id for s in scheme_list}
    for item in items:
        if not isinstance(item, dict):
            continue
        link = canonical_url(item.get("url") or item.get("source_url"))
        title = clean(item.get("title") or item.get("headline"), 180)
        stamp = published_date(item.get("published_at") or item.get("date"))
        if not link or not title or not stamp or not 0 <= (today - stamp[0]).days <= POLICY_NEWS_DAYS:
            continue
        # An exchange or agency listing page does not prove the content
        # of a particular article/filing. Never promote it to an item URL.
        if urlsplit(link).path.rstrip("/").lower() in {"", "/corporates/ann.html", "/companies-listing/corporate-filings-announcements",
                                                        "/api/corporates-announcements", "/bseindiaapi/api/anngetdata/w", "/allrel.aspx"}:
            continue
        scope = str(item.get("scheme_id") or "").strip().lower()
        declares = item.get("scheme_ids")
        advertised = {str(s).strip().lower() for s in declares if isinstance(s, str) and s.strip()} if isinstance(declares, list) else set()
        if (scope and scope not in accepted_ids) or (advertised and not advertised.intersection(accepted_ids)):
            continue
        kind = source_kind(link)
        headline = normal(title)
        # An official label derives from the destination host, not the text title.
        row = {"evidence_id": "n-" + hashlib.sha256(link.encode()).hexdigest()[:20],
               "title": title, "url": link, "date": stamp[0].isoformat(),
               "published_at": stamp[1], "source": clean(item.get("source") or item.get("exchange") or urlsplit(link).hostname, 70),
               "source_id": clean(item.get("source_id"), 80), "upstream_event_id": clean(item.get("event_id"), 100),
               "event_type": clean(item.get("event_type"), 80), "geography": clean(item.get("geography"), 40),
               "source_kind": kind, "official": kind in {"filing", "issuer", "regulator", "government"},
               "summary": clean(item.get("summary") or item.get("content"), 360)}
        for scheme in scheme_list:
            if (scope and scope != scheme.id) or (advertised and scheme.id not in advertised):
                continue
            cue = next((term for term in _policy_terms(scheme) if contains(headline, term)), None)
            if scope == scheme.id and item.get("source_type") == "SECTOR_RSS" and item.get("event_type") == "SECTOR_NEWS":
                cue = sector_news_cue(scheme.id, title)
                if cue and kind in {"government", "regulator", "editorial"}:
                    policies[scheme.id].append({**row, "scheme_id": scheme.id, "match_reason": f"sector headline: {cue}",
                                                "relevance": "theme_context_only"})
                # Keep whole-sector intake independent from the issuer evidence:
                # watchlist filings and the existing company collector handle those.
                continue
            for stock in scheme.watchlist:
                reason = _issuer_match(item, stock, kind=kind, headline=headline, sector_context=bool(cue))
                if reason and (today - stamp[0]).days <= COMPANY_NEWS_DAYS:
                    companies[stock.symbol.upper()].append({**row, "scheme_id": scheme.id, "match_reason": reason,
                                                             "relevance": "issuer_named"})
            if cue and kind in {"government", "regulator", "filing", "editorial"}:
                # An explicitly scoped feed supplies the route. Unscoped
                # media must have a distinctive policy cue, not a generic beat.
                if kind != "editorial" or ((scope or advertised) and (" " in cue or cue in _THEME_TERMS.get(scheme.id, ()))):
                    policies[scheme.id].append({**row, "scheme_id": scheme.id, "match_reason": f"theme cue: {cue}",
                                                "relevance": "theme_context_only"})
    return dict(companies), dict(policies)


def carry_evidence(*feeds, as_of: date, max_age: int, allowed_schemes, limit: int = 32) -> list[dict]:
    """Scope, deduplicate per theme, and keep original publication on refresh."""
    valid = set(allowed_schemes)
    selected: dict[tuple[str, str], dict] = {}
    for feed in feeds:
        for row in feed or []:
            if not isinstance(row, dict):
                continue
            sid = row.get("scheme_id")
            # Old broad snapshot entries are not eligible for durable reuse.
            if sid not in valid or not row.get("match_reason") or not row.get("relevance"):
                continue
            link = canonical_url(row.get("url"))
            stamp = published_date(row.get("published_at") or row.get("date"))
            if not link or not stamp or not 0 <= (as_of - stamp[0]).days <= max_age:
                continue
            key = (sid, link)
            normalized = {**row, "url": link, "date": stamp[0].isoformat(), "published_at": stamp[1],
                          "source_kind": source_kind(link)}
            if old := selected.get(key):
                primary = min((old, normalized), key=lambda r: r["date"])
                longer = max((old, normalized), key=lambda r: len(str(r.get("summary") or "")))
                normalized = {**primary, "summary": longer.get("summary", "")}
            selected[key] = normalized
    # Within the same publication date, first-party evidence comes before media.
    return sorted(selected.values(), key=lambda r: (-date.fromisoformat(r["date"]).toordinal(),
                                                    _TRUST.get(r["source_kind"], 7), r["url"], r["scheme_id"]))[:limit]


def build_intake(ingested: dict, as_of: datetime) -> dict:
    raw = ingested.get("generated_at")
    timestamp = None
    if isinstance(raw, str) and len(raw) > 10:
        try:
            timestamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=INDIA_TIME)
        except ValueError:
            pass
    age = (as_of - timestamp).total_seconds() / 3600 if timestamp else None
    issues = []
    checked = []
    for row in [*(ingested.get("source_errors") or []), *(ingested.get("source_health_records") or [])]:
        if not isinstance(row, dict):
            continue
        source = clean(row.get("source") or row.get("source_id"), 120)
        if not source:
            continue
        sid = row.get("scheme_id")
        declared = [value for value in (row.get("scheme_ids") or []) if isinstance(value, str) and value] if isinstance(row.get("scheme_ids"), list) else []
        parts = source.split("::")
        if not sid and len(parts) >= 2 and parts[0] in {"coordinator", "include_scheme"}:
            sid = parts[1]
        declared = [sid] if isinstance(sid, str) and sid else declared
        status = str(row.get("status") or ("FAILED" if row.get("error") else "")).upper()
        if status == "DISABLED" or not status:
            continue
        for scope in declared or [None]:
            item = {"source": source, **({"scheme_id": scope} if scope else {})}
            target = checked if status in {"OK", "HEALTHY", "EMPTY", "FILTERED_EMPTY", "NO_MATCH", "NO_MATCHES", "SUCCESS"} else issues
            if item not in target:
                target.append(item)
    stale = age is None or age < -0.1 or age > 30
    state = ("STALE" if stale and age is not None and age >= 0 else
             "UNKNOWN" if stale else "PARTIAL" if issues else "READY" if checked else "UNKNOWN")
    return {"generated_at": timestamp.isoformat() if timestamp and age is not None and age >= -0.1 else None,
            "stale": stale, "status": state, "age_hours": round(age, 1) if age is not None else None,
            "failed_sources": issues[:100], "checked_sources": checked[:100]}


def scheme_intake_status(intake, scope: str) -> str:
    if intake["status"] in {"UNKNOWN", "STALE"}:
        return intake["status"]
    if any(not x.get("scheme_id") or x.get("scheme_id") == scope for x in intake["failed_sources"]):
        return "PARTIAL"
    return "READY" if any(not x.get("scheme_id") or x.get("scheme_id") == scope for x in intake["checked_sources"]) else "UNKNOWN"
