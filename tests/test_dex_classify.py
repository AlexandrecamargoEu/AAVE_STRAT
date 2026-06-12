from services.dex.classify import classify_pool_type, parse_fee_pct, cex_match

TYPES = {"uniswap-v3": "CL", "uniswap-v2": "AMM", "raydium-amm": "AMM",
         "curve-dex": "StableSwap", "joe-v2.2": "LB"}
MARKERS = {"Concentrated": "CL", "Standard": "AMM", "CL": "CL"}
WRAP = {"WETH": "ETH", "WBTC": "BTC", "USDBC": "USDC", "USDC.E": "USDC"}
COINS = {"ETH", "BTC", "USDC", "USDT", "PEPE"}


def test_type_slug_map_and_unknown():
    assert classify_pool_type("uniswap-v3", "0.3%", TYPES, MARKERS) == "CL"
    assert classify_pool_type("curve-dex", None, TYPES, MARKERS) == "StableSwap"
    assert classify_pool_type("some-new-dex", None, TYPES, MARKERS) == "?"


def test_type_meta_marker_beats_slug():
    # raydium-amm hosts BOTH kinds; poolMeta disambiguates per pool
    assert classify_pool_type("raydium-amm", "Concentrated", TYPES, MARKERS) == "CL"
    assert classify_pool_type("raydium-amm", "Standard - x", TYPES, MARKERS) == "AMM"
    assert classify_pool_type("pharaoh-v3", "CL 0.05%", TYPES, MARKERS) == "CL"


def test_fee_only_unambiguous_percent():
    assert parse_fee_pct("0.3%") == 0.3
    assert parse_fee_pct("CL 0.05%") == 0.05
    assert parse_fee_pct("0.01%") == 0.01
    assert parse_fee_pct("CL1 - 0.00") is None      # aerodrome tick-spacing, NOT a fee
    assert parse_fee_pct("Standard - 4") is None
    assert parse_fee_pct("100%") is None             # cetus junk guard: fee > 10% is not a tier
    assert parse_fee_pct(None) is None


def test_cex_match_states():
    assert cex_match("WETH-USDC", COINS, WRAP) == "full"      # wrapper fold both legs
    assert cex_match("PEPE-OBSCURETOKEN", COINS, WRAP) == "partial"
    assert cex_match("FOO-BAR", COINS, WRAP) == "none"
    assert cex_match("WETH-USDC", set(), WRAP) == "?"          # no Binance data -> never guess
    # tri-pool: full only if ALL legs match, else partial when any does
    assert cex_match("WETH-USDBC-USDT", COINS, WRAP) == "full"
    assert cex_match("WETH-FOO-USDT", COINS, WRAP) == "partial"


def test_cex_match_space_padded_and_single_leg():
    assert cex_match("WETH - USDC", COINS, WRAP) == "full"   # space-padded dashes (real DefiLlama)
    assert cex_match("WETH", COINS, WRAP) == "full"          # single-leg pool (e.g. balancer one-sided)


from services.dex.classify import family_covered

def test_family_covered_poc_anchors():
    fams = ["uniswap", "aerodrome", "curve", "raydium", "orca"]
    # chain-suffixed variants ARE covered (the Base dupe lesson: ~100 escapes w/ exact ids)
    assert family_covered("uniswap-v4-base", fams)
    assert family_covered("aerodrome-slipstream-3", fams)
    assert family_covered("curve-base", fams)
    assert family_covered("orca", fams)
    # gap DEXes are NOT
    assert not family_covered("hydrex-integral", fams)
    assert not family_covered("meteora-damm-v2", fams)
    assert not family_covered("pumpswap", fams)
    # boundary: 'curvex' is a different protocol, not the curve family
    assert not family_covered("curvex", fams)


def test_gt_dex_types_known_gap_dexes():
    from config.config import load_dex_types
    t = load_dex_types()["type_by_project"]
    assert t["meteora-dlmm"] == "LB" and t["meteora-damm-v2"] == "AMM"
    assert t["pumpswap"] == "AMM" and t["sunswap-v3"] == "CL"
