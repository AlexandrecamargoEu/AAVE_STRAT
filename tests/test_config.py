from config.config import (
    settings, load_stable_symbols, load_lav_buckets,
    load_chains, load_projects,
)


def test_settings_defaults_load():
    assert settings.MIN_TVL_USD == 10_000
    assert settings.SNAPSHOT_INTERVAL_MIN == 60
    assert settings.STALENESS_BANNER_HOURS == 3


def test_stable_symbols_contains_majors():
    s = load_stable_symbols()
    for sym in ("USDT", "USDC", "DAI", "USD1", "USDE", "GHO"):
        assert sym in s


def test_lav_buckets_well_formed():
    lav = load_lav_buckets()
    assert lav["default_bucket"] == "B"
    assert lav["buckets"]["A"]["discount_pct"] == 0.0
    assert "AAVE" in lav["buckets"]["A"]["tokens"]
    assert "XVS" in lav["buckets"]["B"]["tokens"]


def test_chains_eth_and_tron_not_excluded():
    """Per spec 2b.I (Paul 28-mai)."""
    chains = load_chains()["chains"]
    assert chains["Ethereum"]["excluded"] is False
    assert chains["Tron"]["excluded"] is False
    assert chains["BSC"]["bridge_cost_usd"] == 0.29


def test_projects_has_aave_and_venus():
    p = load_projects()
    assert p["aave-v3"]["primary_reward"] == "AAVE"
    assert p["venus-core-pool"]["primary_reward"] == "XVS"


def test_normalize_symbol_maps_tether_glyph_and_uppercases():
    from config.config import normalize_symbol
    # Tether's stylized ₮ (U+20AE) -> T, so DefiLlama's USD₮ / USD₮0 match our stable list
    assert normalize_symbol("USD₮") == "USDT"
    assert normalize_symbol("USD₮0") == "USDT0"
    assert normalize_symbol("usdc") == "USDC"
    # punctuation in legit tickers must be preserved (USDC.E / BTC.B are real symbols)
    assert normalize_symbol("USDC.E") == "USDC.E"
    assert normalize_symbol("BTC.B") == "BTC.B"
    assert normalize_symbol(None) == ""
    assert normalize_symbol("") == ""


def test_asset_class_maps_tickers_to_binance_classes():
    from config.config import asset_class
    assert asset_class("WETH") == "ETH"
    assert asset_class("ETH") == "ETH"
    assert asset_class("WBTC") == "BTC"
    assert asset_class("BTCB") == "BTC"
    assert asset_class("BTC.B") == "BTC"
    assert asset_class("USD₮") == "USDT"     # glyph normalizes (T0) then matches
    assert asset_class("USDC.E") == "USDC"
    assert asset_class("DAI") is None         # a stable, but NOT a starting-capital class
    assert asset_class(None) is None


def test_load_gas_config_shape():
    from config.config import load_gas_config
    cfg = load_gas_config()
    # gas units validated empirically against real Aave V3 receipts (PoC 06-jun)
    assert cfg["gas_units"]["supply"] == 160_000
    assert cfg["gas_units"]["borrow"] == 300_000
    assert set(cfg["gas_units"]) == {"approve", "supply", "borrow", "repay", "withdraw", "transfer"}
    # every RPC-covered chain has >= 2 fallback URLs and a native coin id
    for chain, urls in cfg["rpcs"].items():
        assert len(urls) >= 2, chain
        assert chain in cfg["native_coin"], chain
    # stables map to None (=$1), volatile classes map to a coingecko id
    assert cfg["class_coin"]["USDC"] is None
    assert cfg["class_coin"]["ETH"] == "coingecko:ethereum"
    assert cfg["class_coin"]["BTC"] == "coingecko:bitcoin"


def test_binance_bridgeable_evm_chains_have_gas_coverage():
    """Chains routes can bridge to via Binance must be priceable, else any route
    touching them yields cost=null (Paul, 09-jun: Celo route showed Cost '—' because
    Celo had no gas config though its pools were in scope)."""
    from config.config import load_gas_config, load_chains
    g = load_gas_config(); chains = load_chains()["chains"]
    for ch in ("Celo", "Opbnb", "ZKsync Era"):
        assert ch in g["rpcs"], f"{ch} missing from gas.json rpcs"
        assert ch in g["native_coin"], f"{ch} missing from gas.json native_coin"
        assert ch in chains, f"{ch} missing from chains.json flat fallback"


def test_settings_has_gas_cache_path():
    from config.config import Settings
    # Check the class-level default, not the singleton (which may be patched by autouse fixture).
    default = Settings.model_fields["GAS_PRICES_CACHE"].default
    assert default is not None and str(default).endswith("gas_prices.json")


def test_load_dex_types_shape():
    from config.config import load_dex_types
    cfg = load_dex_types()
    assert cfg["type_by_project"]["uniswap-v3"] == "CL"
    assert cfg["meta_markers"]["Concentrated"] == "CL"
    assert cfg["wrapper_map"]["WETH"] == "ETH"
    assert "Dexes" in cfg["dex_categories"]


def test_load_gt_source_shape():
    from config.config import load_gt_source
    cfg = load_gt_source()
    assert cfg["networks"]["solana"] == "Solana"
    assert cfg["networks"]["sui-network"] == "Sui"      # PoC: 'sui' 404s
    assert "uniswap" in cfg["covered_families"]
    assert "near-intents" in cfg["exclude_dexes"]
    for k in ("page_cap", "vol_stop_usd", "liq_floor_usd", "throttle_s"):
        assert cfg[k] > 0
