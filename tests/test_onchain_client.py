import pytest
from sources.onchain.client import OnchainClient

UNIV3 = {"selector": "0xddca3f43", "ret": "uint", "denom": 10000}


class _FakeClient(OnchainClient):
    """Override the single I/O method so the orchestration is tested offline."""
    def __init__(self, by_addr):
        super().__init__()
        self._by_addr = by_addr   # {address: return_hex or Exception}

    async def _eth_call(self, url, to, data):
        v = self._by_addr[to]
        if isinstance(v, Exception):
            raise v
        return v


@pytest.mark.asyncio
async def test_fetch_fees_maps_pool_ids():
    calls = [
        {"pool_id": "a", "chain": "Arbitrum", "address": "0xAAA", "fam": UNIV3},
        {"pool_id": "b", "chain": "Arbitrum", "address": "0xBBB", "fam": UNIV3},
    ]
    client = _FakeClient({"0xAAA": "0x" + f"{500:064x}",
                          "0xBBB": "0x" + f"{3000:064x}"})
    async with client:
        out = await client.fetch_fees({"Arbitrum": ["http://rpc"]}, calls)
    assert out == {"a": 0.05, "b": 0.3}


@pytest.mark.asyncio
async def test_fetch_fees_failopen_skips_bad():
    calls = [
        {"pool_id": "a", "chain": "Arbitrum", "address": "0xAAA", "fam": UNIV3},
        {"pool_id": "b", "chain": "Arbitrum", "address": "0xBBB", "fam": UNIV3},
        {"pool_id": "c", "chain": "NoRpc",    "address": "0xCCC", "fam": UNIV3},
    ]
    client = _FakeClient({"0xAAA": "0x" + f"{500:064x}",
                          "0xBBB": RuntimeError("revert")})
    async with client:
        out = await client.fetch_fees({"Arbitrum": ["http://rpc"]}, calls)
    # b reverted -> skipped; c has no configured RPC -> skipped
    assert out == {"a": 0.05}
