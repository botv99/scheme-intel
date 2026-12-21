from scheme_intel.schemes import registry
from scheme_intel.schemes.registry import SchemeRegistry


def test_optional_yaml_extends_registry_without_changing_builtins(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "SCHEME_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(SchemeRegistry, "_schemes", {})
    monkeypatch.setattr(SchemeRegistry, "_loaded_config_dirs", set())
    monkeypatch.setattr(SchemeRegistry, "load_dynamic_stocks", lambda: None)
    (tmp_path / "research.yaml").write_text(
        "id: future_theme\nname: Future research theme\n"
        "watchlist:\n  - name: Example\n    symbol: demo.ns\n",
        encoding="utf-8",
    )
    (tmp_path / "z-duplicate.yaml").write_text("id: future_theme\nname: Wrong duplicate\n")
    (tmp_path / "reserved.yaml").write_text("id: gobardhan\nname: Wrong replacement\n")
    (tmp_path / "off.yaml").write_text("id: disabled_theme\nname: Disabled\nenabled: false\n")
    (tmp_path / "broken.yaml").write_text("id: broken_theme\nname: [\n")
    (tmp_path / "typo.yaml").write_text("id: typo_theme\nname: Typo\nwatclist: []\n")
    (tmp_path / "duplicate-stock.yaml").write_text(
        "id: duplicate_stock\nname: Duplicate stock\nwatchlist:\n"
        "  - {name: First, symbol: demo.ns}\n"
        "  - {name: Second, symbol: DEMO.NS}\n"
    )

    assert set(SchemeRegistry.list_scheme_ids()) == {
        "gobardhan", "samudra_manthan", "pharma_cdmo", "future_theme", "disabled_theme",
    }
    ticker = SchemeRegistry.get("future_theme").get_stock("DEMO")
    assert ticker.symbol == "DEMO.NS"
    assert ticker.scheme_id == "future_theme"
    assert SchemeRegistry.get("future_theme").name == "Future research theme"
    assert SchemeRegistry.get("gobardhan").name != "Wrong replacement"
    assert "disabled_theme" not in {s.id for s in SchemeRegistry.get_active_schemes()}
