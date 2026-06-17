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


def test_resolve_protocol_volumes_fuzzy_name_match():
    from services.dex.classify import resolve_protocol_volumes
    overview = [
        {"name": "DeDust", "total24h": 920857, "total7d": 6400000},
        {"name": "Curve DEX", "total24h": 176000000, "total7d": 1190000000},
        {"name": "Orca", "total24h": 225000000},                       # no 7d key at all
        {"name": "PumpSwap", "total24h": 40000000, "total7d": None},   # 7d null
        {"name": "SunSwap V3", "total24h": None, "total7d": 350000000},  # 7d only
        {"name": "Uniswap", "total24h": 999},           # must NOT leak onto unrelated ids
        {"name": "NoVolume", "total24h": None, "total7d": None},
    ]
    ours = ["dedust", "curve-dex", "orca-dex", "pumpswap", "sunswap-v3",
            "hydrex-integral", "novolume"]
    out = resolve_protocol_volumes(overview, ours)
    assert out["dedust"] == {"d1": 920857, "d7": 6400000}
    assert out["curve-dex"] == {"d1": 176000000, "d7": 1190000000}  # strip('Curve DEX')
    assert out["orca-dex"] == {"d1": 225000000, "d7": None}         # suffix-dex tolerated
    assert out["pumpswap"] == {"d1": 40000000, "d7": None}
    assert out["sunswap-v3"] == {"d1": None, "d7": 350000000}       # 7d-only still resolved
    assert "hydrex-integral" not in out           # no match -> absent, never guessed
    assert "novolume" not in out                  # both windows null -> absent


def test_resolve_protocol_volumes_alias_for_renamed_dex():
    """Renamed DEXes the fuzzy matcher can't bridge get an explicit alias
    (our slug -> DefiLlama name/slug). Paul 12-jun: rhea-finance (GT) is the
    renamed Ref Finance = DefiLlama 'Rhea Dex', so its $130M 7d was lost."""
    from services.dex.classify import resolve_protocol_volumes
    overview = [
        {"name": "Rhea Dex", "total24h": 18248853, "total7d": 130441008},
        {"name": "Curve DEX", "total24h": 176000000, "total7d": 1190000000},
    ]
    ours = ["rhea-finance", "curve-dex"]
    assert "rhea-finance" not in resolve_protocol_volumes(overview, ours)
    out = resolve_protocol_volumes(overview, ours, aliases={"rhea-finance": "rhea-dex"})
    assert out["rhea-finance"] == {"d1": 18248853, "d7": 130441008}
    assert out["curve-dex"] == {"d1": 176000000, "d7": 1190000000}  # fuzzy still works
    out2 = resolve_protocol_volumes(overview, ["mystery"], aliases={"mystery": "nowhere"})
    assert "mystery" not in out2


def test_cex_legs_per_leg_spot_futures_withdraw():
    """Paul 12-jun: per pool, per LEG — is the asset on Binance spot? futures?
    (instead of one aggregated icon / % per platform). Wrapper folding applies."""
    from services.dex.classify import cex_legs
    wrap = {"WETH": "ETH", "WBTC": "BTC"}
    spot = {"ETH", "USDC", "SOL", "USDT"}
    fut = {"ETH", "SOL"}
    wd = {"ETH", "USDC"}
    assert cex_legs("WETH-USDC", spot, fut, wd, wrap) == [
        {"sym": "WETH", "spot": True, "fut": True, "wd": True},    # folded to ETH
        {"sym": "USDC", "spot": True, "fut": False, "wd": True},
    ]
    assert cex_legs("SOL-BONK", spot, fut, wd, wrap) == [
        {"sym": "SOL", "spot": True, "fut": True, "wd": False},
        {"sym": "BONK", "spot": False, "fut": False, "wd": False},
    ]


def test_cex_legs_empty_sets_mean_unknown():
    """No Binance data cached -> None per flag (renders '?'), never False."""
    from services.dex.classify import cex_legs
    legs = cex_legs("SOL-USDT", set(), set(), set(), {})
    assert legs == [{"sym": "SOL", "spot": None, "fut": None, "wd": None},
                    {"sym": "USDT", "spot": None, "fut": None, "wd": None}]
    assert cex_legs("", {"ETH"}, {"ETH"}, {"ETH"}, {}) == []


def test_classify_pool_type_suffix_heuristic():
    """Paul 12-jun (top-50 backfill): slug suffix is a reliable type signal for the
    long tail of forks — explicit map still wins (mento-v3 is StableSwap, not CL)."""
    from services.dex.classify import classify_pool_type
    tbp = {"mento-v3": "StableSwap"}
    assert classify_pool_type("hyperswap-v2", None, tbp, {}) == "AMM"
    assert classify_pool_type("camelot-v2", None, tbp, {}) == "AMM"
    assert classify_pool_type("smardex-amm", None, tbp, {}) == "AMM"
    assert classify_pool_type("flowx-v3", None, tbp, {}) == "CL"
    assert classify_pool_type("hercules-v3", None, tbp, {}) == "CL"
    assert classify_pool_type("supernova-cl", None, tbp, {}) == "CL"
    assert classify_pool_type("metropolis-dlmm", None, tbp, {}) == "LB"
    assert classify_pool_type("mento-v3", None, tbp, {}) == "StableSwap"  # map beats suffix
    assert classify_pool_type("kaspacom-dex", None, tbp, {}) == "?"       # no signal -> ?


def test_dex_types_top50_backfill_entries():
    """Non-suffix top-50 DEXes get explicit, verified types (12-jun audit)."""
    from config.config import load_dex_types
    t = load_dex_types()["type_by_project"]
    assert t["fluid-dex"] == "CL"            # uni v2/v3 hybrid, auto-rebalancing range
    assert t["turbos"] == "CL"               # Sui CLMM
    assert t["sushiswap"] == "AMM"
    assert t["pancakeswap-amm"] == "AMM"
    assert t["osmosis-dex"] == "AMM"
    assert t["wombat-exchange"] == "StableSwap"
    assert t["maverick-v2"] == "LB"          # dynamic-distribution bins


def test_dex_types_gap_backfill_by_tvl():
    """Paul 12-jun round 2 ('filling in the - results'): the residual '?' projects
    ranked by TVL, each verified before entry. Sample across the families."""
    from config.config import load_dex_types
    t = load_dex_types()["type_by_project"]
    assert t["aerodrome-v1"] == "AMM"        # Solidly basic pools ($106M)
    assert t["tonco"] == "CL"                # TON CLMM
    assert t["ekubo"] == "CL"                # singleton CL (Starknet/EVM)
    assert t["bluefin-spot"] == "CL"         # Sui CLMM
    assert t["hyperion"] == "CL"             # Aptos CLMM
    assert t["icpswap"] == "CL"              # uni-v3 style on ICP
    assert t["sparkdex-v3.1"] == "CL"        # '.1' defeats the -v3 suffix rule
    assert t["dedust"] == "AMM"
    assert t["ston.fi"] == "AMM"
    assert t["minswap-dex"] == "AMM"
    assert t["mim-swap"] == "StableSwap"     # Abracadabra MIMswap (curve-style)
    assert t["ferro"] == "StableSwap"        # saddle fork on Cronos
    assert t["bex"] == "Weighted"            # Berachain BEX = Balancer tech
    assert "yuzu-finance" not in t           # unverifiable -> stays '?', never guessed
    assert "fluxion-network" not in t


def test_dex_default_fees_fixed_fee_forks_only():
    """Protocol-constant fees for classic fixed-fee AMM forks — dynamic/variable-fee
    DEXes (orca, curve, camelot-v2, joe LB) must NOT be here (never guess)."""
    from config.config import load_dex_types
    f = load_dex_types()["default_fee_by_project"]
    assert f["uniswap-v2"] == 0.3 and f["sushiswap"] == 0.3
    assert f["pancakeswap-amm"] == 0.25
    assert f["quickswap-dex"] == 0.3 and f["pangolin-v2"] == 0.3
    assert f["mdex"] == 0.3                  # classic uni-v2 fork, fixed
    # newly added single-fee AMM forks (doc-sourced)
    assert f["raydium-amm"] == 0.25          # Raydium standard AMM — documented 0.25%
    assert f["sunswap-v2"] == 0.30           # SunSwap V2 = Uniswap V2 fork on TRON — documented 0.30%
    # configurable-per-pool fees verified 12-jun: ston.fi 0-1%, dedust 0.1-1%/0.05%
    for dyn in ("orca-dex", "curve-dex", "camelot-v2", "joe-v2.2", "fluid-dex",
                "smardex-amm", "ston.fi", "dedust"):
        assert dyn not in f
