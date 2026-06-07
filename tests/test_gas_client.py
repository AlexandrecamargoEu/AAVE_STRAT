import pytest
from sources.gas.client import p75_plus_tip, GasClient

def test_p75_plus_tip_picks_75th_percentile_base_fee():
    # 8 blocks, base fees 1..8 gwei -> p75 = 6 gwei (index int(8*0.75)=6 of sorted)
    fees_wei = [int(g * 1e9) for g in (3, 1, 7, 5, 2, 8, 6, 4)]
    fh = {"baseFeePerGas": [hex(w) for w in fees_wei]}
    # tip default 0.1 gwei
    assert p75_plus_tip(fh) == int(7e9) + int(0.1e9)   # sorted[6] == 7 gwei

def test_p75_plus_tip_empty_history_raises():
    with pytest.raises(ValueError):
        p75_plus_tip({"baseFeePerGas": []})

async def test_fetch_gas_prices_falls_back_to_second_rpc(monkeypatch):
    calls = []
    async def fake_rpc(self, url, method, params):
        calls.append((url, method))
        if url == "http://bad":
            raise RuntimeError("down")
        if method == "eth_gasPrice":
            return hex(int(2e9))                       # 2 gwei
        raise AssertionError(method)
    monkeypatch.setattr(GasClient, "_rpc", fake_rpc)
    async with GasClient() as gc:
        out = await gc.fetch_gas_prices({"Base": ["http://bad", "http://good"]})
    assert out == {"Base": int(2e9)}
    assert ("http://good", "eth_gasPrice") in calls

async def test_fetch_gas_prices_ethereum_uses_feehistory(monkeypatch):
    async def fake_rpc(self, url, method, params):
        assert method == "eth_feeHistory"
        return {"baseFeePerGas": [hex(int(1e9))] * 4}
    monkeypatch.setattr(GasClient, "_rpc", fake_rpc)
    async with GasClient() as gc:
        out = await gc.fetch_gas_prices({"Ethereum": ["http://x"]})
    assert out["Ethereum"] == int(1e9) + int(0.1e9)    # p75 of flat 1 gwei + tip

async def test_fetch_gas_prices_all_rpcs_down_omits_chain(monkeypatch):
    async def fake_rpc(self, url, method, params):
        raise RuntimeError("down")
    monkeypatch.setattr(GasClient, "_rpc", fake_rpc)
    async with GasClient() as gc:
        out = await gc.fetch_gas_prices({"Base": ["http://a", "http://b"]})
    assert out == {}                                   # omitted, never guessed

async def test_fetch_coin_prices_success_and_null_skipped(monkeypatch):
    class FakeResp:
        def raise_for_status(self): pass
        async def json(self, content_type=None):
            return {"coins": {"coingecko:ethereum": {"price": 1570.0},
                              "coingecko:mantle": {"price": None}}}
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
    class FakeSession:
        def get(self, url): return FakeResp()
    gc = GasClient(session=FakeSession())
    out = await gc.fetch_coin_prices(["coingecko:ethereum", "coingecko:mantle"])
    assert out == {"coingecko:ethereum": 1570.0}      # null price skipped

async def test_fetch_coin_prices_failure_returns_empty():
    class FakeSession:
        def get(self, url): raise RuntimeError("llama down")
    gc = GasClient(session=FakeSession())
    assert await gc.fetch_coin_prices(["coingecko:ethereum"]) == {}

async def test_fetch_coin_prices_empty_input_no_call():
    gc = GasClient(session=None)                       # would crash if it tried a call
    assert await gc.fetch_coin_prices([]) == {}
