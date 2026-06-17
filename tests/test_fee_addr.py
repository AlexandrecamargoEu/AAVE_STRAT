from services.dex.fee_addr import resolve_pool_address

ADDR_MAP = {"Arbitrum|USDC-USDT|camelot-v3": ["0xBBB", 999.0]}


def test_gt_pool_uses_pool_id_address():
    # source='gt' rows carry the address in the pool_id directly
    a = resolve_pool_address("gt:arbitrum:0xDEAD", "Arbitrum", "uniswap-v3",
                             "WETH-USDC", ADDR_MAP)
    assert a == "0xDEAD"


def test_llama_pool_resolves_via_harvest_map():
    a = resolve_pool_address("some-llama-uuid", "Arbitrum", "camelot-v3",
                             "USDC-USDT", ADDR_MAP)
    assert a == "0xBBB"


def test_unresolvable_returns_none():
    a = resolve_pool_address("some-llama-uuid", "Base", "unknown-dex",
                             "X-Y", ADDR_MAP)
    assert a is None
