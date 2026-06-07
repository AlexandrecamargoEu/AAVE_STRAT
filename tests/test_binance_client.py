import pytest
from sources.binance.client import BinanceClient


async def test_fetch_returns_empty_without_credentials():
    c = BinanceClient(api_key="", api_secret="")
    async with c:
        assert await c.fetch_capital_config() == []


def test_sign_appends_hmac_signature():
    c = BinanceClient(api_key="k", api_secret="secret")
    signed = c._sign({"timestamp": 1, "recvWindow": 5000})
    assert "signature=" in signed
    assert signed.startswith("timestamp=1&recvWindow=5000")
    # deterministic HMAC-SHA256 of the query under key 'secret'
    import hmac, hashlib
    expect = hmac.new(b"secret", b"timestamp=1&recvWindow=5000", hashlib.sha256).hexdigest()
    assert signed.endswith("&signature=" + expect)


async def test_public_fallback_used_only_when_opted_in(monkeypatch):
    sample = [{"coin": "USDT", "networkList": []}]
    async def fake_public(self): return sample
    monkeypatch.setattr(BinanceClient, "_fetch_public", fake_public)
    async with BinanceClient(api_key="", api_secret="", public_fallback=True) as c:
        assert await c.fetch_capital_config() == sample
    async with BinanceClient(api_key="", api_secret="") as c:    # default: off
        assert await c.fetch_capital_config() == []
