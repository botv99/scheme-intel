"""
Central Scheme Registry for Scheme-Intel.
Enables pluggable multi-scheme discovery and isolation across the platform.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import yaml
from .models import SchemeConfig, SchemeSource, SchemeStock
from ..logger import get_logger

logger = get_logger(__name__)

SCHEME_CONFIG_DIR = Path(__file__).resolve().parents[3] / "config" / "schemes"
BUILTIN_SCHEME_IDS = frozenset({"gobardhan", "samudra_manthan", "pharma_cdmo"})
SCHEME_ID = re.compile(r"[a-z][a-z0-9_]{0,39}")


def _validate_yaml_scheme(payload: Any) -> SchemeConfig:
    """Validate optional theme files without changing built-in config semantics."""
    if not isinstance(payload, dict):
        raise ValueError("expected a mapping at the document root")

    def check_fields(record: Any, model: type, label: str) -> None:
        if not isinstance(record, dict):
            raise ValueError(f"{label} must be a mapping")
        unknown = set(record) - model.model_fields.keys()
        if unknown:
            raise ValueError(f"{label} has unknown fields: {', '.join(sorted(map(str, unknown)))}")

    check_fields(payload, SchemeConfig, "scheme")
    for field, model in (("sources", SchemeSource), ("watchlist", SchemeStock)):
        if field not in payload:
            continue
        if not isinstance(payload[field], list):
            raise ValueError(f"{field} must be a list")
        for row in payload[field]:
            check_fields(row, model, field)

    scheme = SchemeConfig.model_validate(payload)
    if not SCHEME_ID.fullmatch(scheme.id):
        raise ValueError("id must be lowercase snake_case (1–40 characters)")
    if not scheme.name.strip():
        raise ValueError("name must not be blank")

    source_ids: set[str] = set()
    for source in scheme.sources:
        key = source.id.strip().lower()
        if not key or key in source_ids:
            raise ValueError("sources require nonblank, unique ids")
        source_ids.add(key)
        url = urlsplit(source.url)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
            raise ValueError(f"source {source.id!r} must use an HTTP(S) URL without credentials")

    symbols: set[str] = set()
    for stock in scheme.watchlist:
        symbol = stock.symbol.strip().upper()
        if not symbol or not stock.name.strip():
            raise ValueError("watchlist requires a symbol and company name")
        if symbol in symbols:
            raise ValueError(f"duplicate watchlist symbol: {symbol}")
        if stock.scheme_id and stock.scheme_id != scheme.id:
            raise ValueError(f"{symbol} has a conflicting scheme_id")
        symbols.add(symbol)
        stock.symbol = symbol
        stock.scheme_id = scheme.id
    return scheme


class SchemeRegistry:
    """Central registry holding registered government schemes."""

    _schemes: Dict[str, SchemeConfig] = {}
    _active_scheme_id: str = "gobardhan"
    _loaded_config_dirs: set[Path] = set()

    @classmethod
    def ensure_defaults(cls) -> None:
        """Ensure the built-in and configured schemes are registered."""
        if "gobardhan" not in cls._schemes:
            try:
                from .gobardhan.config import GOBARDHAN_CONFIG
                cls.register(GOBARDHAN_CONFIG)
            except Exception as e:
                logger.debug("Failed auto-registering GOBARdhan: %s", e)

        if "samudra_manthan" not in cls._schemes:
            try:
                from .samudra_manthan.config import SAMUDRA_MANTHAN_CONFIG
                cls.register(SAMUDRA_MANTHAN_CONFIG)
            except Exception as e:
                logger.debug("Failed auto-registering Samudra Manthan: %s", e)

        if "pharma_cdmo" not in cls._schemes:
            try:
                from .pharma_cdmo.config import PHARMA_CDMO_CONFIG
                cls.register(PHARMA_CDMO_CONFIG)
            except Exception as e:
                logger.debug("Failed auto-registering Pharma CDMO: %s", e)

        cls.load_yaml_schemes()
        cls.load_dynamic_stocks()

    @classmethod
    def load_yaml_schemes(cls, directory: Optional[Path] = None) -> List[str]:
        """Load optional YAML files once per process. Invalid files never replace a scheme."""
        root = Path(directory or SCHEME_CONFIG_DIR).resolve()
        if root in cls._loaded_config_dirs:
            return []
        cls._loaded_config_dirs.add(root)
        loaded: List[str] = []
        for path in sorted(root.glob("*.yaml")):
            try:
                scheme = _validate_yaml_scheme(yaml.safe_load(path.read_text(encoding="utf-8")))
                if scheme.id in BUILTIN_SCHEME_IDS or scheme.id in cls._schemes:
                    raise ValueError(f"scheme id {scheme.id!r} is already reserved or registered")
                cls.register(scheme)
                loaded.append(scheme.id)
            except (OSError, ValueError, yaml.YAMLError) as exc:
                logger.warning("Skipping scheme configuration %s: %s", path.name, exc)
        return loaded

    @classmethod
    def load_dynamic_stocks(cls) -> None:
        """Load approved dynamic discovery stocks from storage into registered schemes."""
        try:
            from ..discovery.store import DynamicDiscoveryStore
            store = DynamicDiscoveryStore()
            stocks = store.load_approved_stocks()
            for stock in stocks:
                sid = (getattr(stock, "scheme_id", None) or "").lower()
                if sid and sid in cls._schemes:
                    cls._schemes[sid].add_stock(stock)
        except Exception as e:
            logger.debug("Failed loading dynamic approved stocks: %s", e)

    @classmethod
    def add_stock_to_scheme(cls, scheme_id: str, stock: SchemeStock) -> bool:
        """Dynamically add an approved stock to a registered scheme watchlist."""
        cls.ensure_defaults()
        scheme = cls.get(scheme_id)
        if not scheme:
            return False
        return scheme.add_stock(stock)

    @classmethod
    def register(cls, scheme: SchemeConfig) -> None:
        """Register a new scheme configuration."""
        cls._schemes[scheme.id.lower()] = scheme
        logger.debug("Registered scheme: %s (%s)", scheme.name, scheme.id)

    @classmethod
    def register_scheme(cls, scheme: SchemeConfig) -> None:
        """Alias for register to adhere to specification."""
        cls.register(scheme)

    @classmethod
    def get(cls, scheme_id: str) -> Optional[SchemeConfig]:
        """Retrieve a registered scheme by ID."""
        cls.ensure_defaults()
        return cls._schemes.get(scheme_id.lower())

    @classmethod
    def get_scheme(cls, scheme_id: str) -> Optional[SchemeConfig]:
        """Alias for get to adhere to specification."""
        return cls.get(scheme_id)

    @classmethod
    def get_config(cls, scheme_id: str) -> Optional[SchemeConfig]:
        """Retrieve the configuration for a given scheme."""
        return cls.get(scheme_id)

    @classmethod
    def is_enabled(cls, scheme_id: str) -> bool:
        """Check if a registered scheme is currently enabled."""
        scheme = cls.get(scheme_id)
        return bool(scheme and scheme.enabled)

    @classmethod
    def get_sources(cls, scheme_id: str) -> List[SchemeSource]:
        """Get all configured sources for a scheme."""
        scheme = cls.get(scheme_id)
        return scheme.sources if scheme else []

    @classmethod
    def get_watchlist(cls, scheme_id: str) -> List[SchemeStock]:
        """Get the full watchlist for a scheme."""
        scheme = cls.get(scheme_id)
        return scheme.watchlist if scheme else []

    @classmethod
    def get_rules(cls, scheme_id: str) -> Dict[str, Any]:
        """Get the rules dictionary for a scheme."""
        scheme = cls.get(scheme_id)
        return scheme.rules if scheme else {}

    @classmethod
    def get_active(cls) -> SchemeConfig:
        """Get the default active scheme (defaults to GOBARdhan)."""
        cls.ensure_defaults()
        scheme = cls.get(cls._active_scheme_id)
        if not scheme:
            from .gobardhan.config import GOBARDHAN_CONFIG
            cls.register(GOBARDHAN_CONFIG)
            return GOBARDHAN_CONFIG
        return scheme

    @classmethod
    def set_active(cls, scheme_id: str) -> None:
        """Set the process-level default fallback scheme ID."""
        cls.ensure_defaults()
        if scheme_id.lower() not in cls._schemes:
            raise KeyError(f"Scheme '{scheme_id}' is not registered.")
        cls._active_scheme_id = scheme_id.lower()

    @classmethod
    def list_schemes(cls) -> List[SchemeConfig]:
        """Return all registered schemes."""
        cls.ensure_defaults()
        return list(cls._schemes.values())

    @classmethod
    def list_scheme_ids(cls) -> List[str]:
        """Return all registered scheme IDs."""
        cls.ensure_defaults()
        return list(cls._schemes.keys())

    @classmethod
    def get_active_schemes(cls) -> List[SchemeConfig]:
        """Return all registered schemes that are currently enabled."""
        cls.ensure_defaults()
        return [s for s in cls._schemes.values() if s.enabled]

    @classmethod
    def clear(cls) -> None:
        """Clear the registry (useful for testing)."""
        cls._schemes.clear()
        cls._loaded_config_dirs.clear()
        cls._active_scheme_id = "gobardhan"
