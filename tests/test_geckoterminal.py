import pytest
from sources.geckoterminal.parse import parse_gt_pool

def _raw(name="WETH / USDC 0.05%", dex="hydrex-integral", reserve="405644.2",
         vol="4026568.9", address="0xPOOL"):
    return {"attributes": {"name": name, "address": address,
                           "reserve_in_usd": reserve,
                           "volume_usd": {"h24": vol}},
            "relationships": {"dex": {"data": {"id": dex}}}}


def test_parse_extracts_symbol_fee_and_numbers():
    p = parse_gt_pool(_raw(), "base", "Base")
    assert p["pool_id"] == "gt:base:0xPOOL"
    assert p["chain"] == "Base" and p["project"] == "hydrex-integral"
    assert p["symbol"] == "WETH-USDC"            # fee token stripped from the pair
    assert p["fee_pct"] == pytest.approx(0.05)    # parsed from the GT name
    assert p["tvl_usd"] == pytest.approx(405644.2)
    assert p["volume_1d"] == pytest.approx(4026568.9)
    assert p["volume_7d"] is None and p["apy_base"] is None


def test_parse_name_without_fee():
    p = parse_gt_pool(_raw(name="JST / USDT", dex="sunswap-v2"), "tron", "Tron")
    assert p["symbol"] == "JST-USDT" and p["fee_pct"] is None


def test_parse_malformed_returns_none():
    assert parse_gt_pool({"attributes": {}}, "x", "X") is None        # no dex/rel
    assert parse_gt_pool(_raw(name="SINGLETOKEN"), "x", "X") is None  # not a pair
    assert parse_gt_pool(_raw(reserve=None, vol=None), "x", "X")["tvl_usd"] == 0.0


def test_parse_missing_volume_is_none_not_zero():
    raw = _raw(); raw["attributes"]["volume_usd"] = {}
    assert parse_gt_pool(raw, "x", "X")["volume_1d"] is None


def test_ohlcv_routes_through_coingecko_when_keyed():
    """With a CoinGecko Demo key, OHLCV goes to api.coingecko.com (separate rate
    limit from the anon crawl) with the auth header; without a key it stays on the
    anonymous GeckoTerminal endpoint. The crawl is unaffected either way."""
    from sources.geckoterminal.client import GeckoTerminalClient
    keyed = GeckoTerminalClient(api_key="CG-test")
    url, headers = keyed._ohlcv_request("solana", "POOLX")
    assert url == "https://api.coingecko.com/api/v3/onchain/networks/solana/pools/POOLX/ohlcv/day"
    assert headers["x-cg-demo-api-key"] == "CG-test"
    anon = GeckoTerminalClient()
    url, headers = anon._ohlcv_request("solana", "POOLX")
    assert url == "https://api.geckoterminal.com/api/v2/networks/solana/pools/POOLX/ohlcv/day"
    assert "x-cg-demo-api-key" not in headers


def test_sum_recent_volume_from_ohlcv():
    """GT pools API has no 7d window; OHLCV /day candles summed give a real per-pool
    7d (Paul 12-jun). Candle = [ts, o, h, l, c, volume]; sum the volume column."""
    from sources.geckoterminal.parse import sum_recent_volume
    candles = [[100 - i, 1, 1, 1, 1, float(v)] for i, v in
               enumerate([10, 20, 30, 40, 50, 60, 70, 80, 90])]
    assert sum_recent_volume(candles, days=7) == 280   # 10+20+...+70
    assert sum_recent_volume(candles[:3], days=7) == 60  # fewer than 7 -> sum what exists
    assert sum_recent_volume([], days=7) is None          # nothing -> None, never 0
    assert sum_recent_volume(None, days=7) is None
    assert sum_recent_volume([[1, 1, 1, 1, 1, "x"], [2, 1, 1, 1, 1, 5]], days=7) == 5
