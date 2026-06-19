from services.rewards.supply_incentives import overlay_supply_incentives
from services.rewards.merkl_match import build_lend_lookup


def _pool(chain, project, symbol, apy_reward=None):
    return {"chain": chain, "project": project, "symbol": symbol,
            "apyBase": 1.0, "apyReward": apy_reward, "tvlUsd": 5e6}


def _lend_opp(chain, proto, symbol, apr):
    return {"chain": {"name": chain}, "protocol": {"id": proto},
            "tokens": [{"symbol": symbol}], "action": "LEND", "apr": apr}


# --- confidence: a single (or agreeing) campaign on the key is CONFIRMED ---

def test_single_merkl_lend_opp_is_confirmed_and_raises():
    pools = [_pool("MegaETH", "aave-v3", "USDM")]
    lend = build_lend_lookup([_lend_opp("MegaETH", "aave", "USDM", 4.88)])
    out = overlay_supply_incentives(pools, lend, {})
    assert out[0]["apyReward"] == 4.88
    assert out[0]["reward_source"] == "merkl_lend"


def test_agreeing_merkl_opps_are_confirmed_to_max():
    """Two vaults on the same key with near-equal APRs -> confident; take the max."""
    pools = [_pool("Base", "morpho-blue", "MWUSDC")]
    lend = build_lend_lookup([
        _lend_opp("Base", "morpho", "MWUSDC", 0.837),
        _lend_opp("Base", "morpho", "MWUSDC", 0.841),
    ])
    out = overlay_supply_incentives(pools, lend, {})
    assert out[0]["apyReward"] == 0.841
    assert out[0]["reward_source"] == "merkl_lend"


# --- confidence: diverging campaigns on the key are UNCERTAIN (the real bug) ---

def test_ambiguous_merkl_lend_does_not_fabricate_apy_reward():
    """termmax RLUSD shape: two different vaults share (chain,proto,underlying)
    with wildly different APRs. We must NOT inject the max into apyReward — that
    fabricates a number we can't attribute and poisons the spread math."""
    pools = [_pool("Ethereum", "termmax", "RLUSD", apy_reward=0.0313)]
    lend = build_lend_lookup([
        _lend_opp("Ethereum", "termmax", "RLUSD", 0.0313),
        _lend_opp("Ethereum", "termmax", "RLUSD", 8.5),
    ])
    out = overlay_supply_incentives(pools, lend, {})
    assert out[0]["apyReward"] == 0.0313          # DefiLlama value untouched
    assert out[0]["reward_source"] == "merkl_uncertain"
    assert out[0]["reward_uncertain"] == 1


def test_uncertain_keeps_existing_zero_reward_out_of_math():
    """morpho USDC shape: 16 vaults, 0% DefiLlama reward. Uncertain -> stays 0,
    flagged, never the max-pick."""
    pools = [_pool("Ethereum", "morpho-blue", "USDC", apy_reward=0.0)]
    lend = build_lend_lookup([
        _lend_opp("Ethereum", "morpho", "USDC", 0.06),
        _lend_opp("Ethereum", "morpho", "USDC", 6.67),
    ])
    out = overlay_supply_incentives(pools, lend, {})
    assert (out[0]["apyReward"] or 0) == 0.0
    assert out[0]["reward_source"] == "merkl_uncertain"


# --- sanity cap: placeholder garbage never enters the candidate set ---

def test_garbage_apr_is_capped_out_leaving_only_legit():
    """Merkl serves placeholder APRs (e.g. 10001). Capped out -> the legit
    single campaign remains and is confirmed."""
    pools = [_pool("Ethereum", "termmax", "RLUSD", apy_reward=0.0313)]
    lend = build_lend_lookup([
        _lend_opp("Ethereum", "termmax", "RLUSD", 5.0),       # legit campaign
        _lend_opp("Ethereum", "termmax", "RLUSD", 10001),     # placeholder garbage
    ])
    out = overlay_supply_incentives(pools, lend, {})
    # garbage capped out -> only the 5.0 remains -> single candidate -> confirmed
    assert out[0]["apyReward"] == 5.0
    assert out[0]["reward_source"] == "merkl_lend"
    assert "reward_uncertain" not in out[0]


# --- ACI Merit path unchanged (confirmed source) ---

def test_aci_merit_plus_self_raises_apy_reward_and_flags_conditional():
    pools = [_pool("Celo", "aave-v3", "WETH")]
    aci = {("Celo", "WETH"): {"merit": 2.08, "self": 2.08}}
    out = overlay_supply_incentives(pools, {}, aci)
    assert out[0]["apyReward"] == 4.16            # merit + self summed within ACI
    assert out[0]["reward_source"] == "aci_merit"
    assert out[0]["incentive_conditional"] == 1   # self present -> gated


def test_overlap_takes_max_not_sum():
    pools = [_pool("Celo", "aave-v3", "WETH")]
    lend = build_lend_lookup([_lend_opp("Celo", "aave", "WETH", 3.0)])
    aci = {("Celo", "WETH"): {"merit": 2.08, "self": 2.08}}   # 4.16 > 3.0
    out = overlay_supply_incentives(pools, lend, aci)
    assert out[0]["apyReward"] == 4.16            # max(3.0, 4.16), NOT 7.16


def test_existing_higher_defillama_reward_kept():
    pools = [_pool("Celo", "aave-v3", "WETH", apy_reward=9.0)]
    aci = {("Celo", "WETH"): {"merit": 2.08, "self": 2.08}}
    out = overlay_supply_incentives(pools, {}, aci)
    assert out[0]["apyReward"] == 9.0             # don't lower an existing reward
    assert out[0]["incentive_conditional"] == 1


def test_untouched_pool_unchanged():
    pools = [_pool("BSC", "venus-core-pool", "USDC")]
    out = overlay_supply_incentives(pools, {}, {})
    assert out[0]["apyReward"] is None
    assert "incentive_conditional" not in out[0]
    assert "reward_uncertain" not in out[0]
