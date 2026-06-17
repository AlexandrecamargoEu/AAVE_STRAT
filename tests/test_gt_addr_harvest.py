from sources.geckoterminal.parse import harvest_gt_addresses


def _p(net, addr, chain, project, symbol, tvl):
    return {"pool_id": f"gt:{net}:{addr}", "chain": chain,
            "project": project, "symbol": symbol, "tvl_usd": tvl}


def test_harvest_keys_and_highest_tvl_wins():
    pools = [
        _p("arbitrum", "0xAAA", "Arbitrum", "camelot-v3", "USDC-USDT", 100.0),
        _p("arbitrum", "0xBBB", "Arbitrum", "camelot-v3", "usdc-usdt", 999.0),  # same pair, more TVL, lowercase
        _p("arbitrum", "0xCCC", "Arbitrum", "uniswap-v3", "WETH-USDC", 50.0),
    ]
    m = harvest_gt_addresses(pools)
    assert m["Arbitrum|USDC-USDT|camelot-v3"][0] == "0xBBB"   # higher TVL wins
    assert m["Arbitrum|WETH-USDC|uniswap-v3"][0] == "0xCCC"
