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


async def test_fetch_spot_assets_trading_base_and_quote(monkeypatch):
    """SPOT exchangeInfo -> sorted union of base+quote assets in TRADING status."""
    info = {"symbols": [
        {"baseAsset": "SOL", "quoteAsset": "USDC", "status": "TRADING"},
        {"baseAsset": "ETH", "quoteAsset": "USDT", "status": "TRADING"},
        {"baseAsset": "DEADCOIN", "quoteAsset": "USDT", "status": "BREAK"},  # not trading
    ]}
    async def fake_get(self, url): return info
    monkeypatch.setattr(BinanceClient, "_get_json", fake_get)
    async with BinanceClient(api_key="", api_secret="") as c:    # keyless: public endpoint
        assert await c.fetch_spot_assets() == ["ETH", "SOL", "USDC", "USDT"]


async def test_fetch_futures_assets_perpetual_only_with_1000_fold(monkeypatch):
    """USD-M exchangeInfo -> TRADING PERPETUAL underlyings; 1000-multiplier tickers
    also yield the plain asset (1000PEPE -> PEPE) so DEX legs match."""
    info = {"symbols": [
        {"baseAsset": "SOL", "status": "TRADING", "contractType": "PERPETUAL"},
        {"baseAsset": "1000PEPE", "status": "TRADING", "contractType": "PERPETUAL"},
        {"baseAsset": "BTC", "status": "TRADING", "contractType": "CURRENT_QUARTER"},  # not perp
        {"baseAsset": "DEAD", "status": "SETTLING", "contractType": "PERPETUAL"},      # not trading
    ]}
    async def fake_get(self, url): return info
    monkeypatch.setattr(BinanceClient, "_get_json", fake_get)
    async with BinanceClient(api_key="", api_secret="") as c:
        assert await c.fetch_futures_assets() == ["1000PEPE", "PEPE", "SOL"]


async def test_fetch_exchange_assets_empty_on_error(monkeypatch):
    """Network/shape failure -> [] (caller keeps last-known-good), never raises."""
    async def boom(self, url): raise RuntimeError("down")
    monkeypatch.setattr(BinanceClient, "_get_json", boom)
    async with BinanceClient(api_key="", api_secret="") as c:
        assert await c.fetch_spot_assets() == []
        assert await c.fetch_futures_assets() == []
