"""Shared pytest config + fixtures."""
import json
from pathlib import Path
import pytest

FIXTURE_DIR = Path(__file__).parent / "fixtures"


def load_fixture(name: str):
    path = FIXTURE_DIR / name
    with path.open(encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def fixture_loader():
    return load_fixture


@pytest.fixture(autouse=True)
def _isolate_cache_settings(tmp_path, monkeypatch):
    """Point all JSON-cache settings at non-existent tmp files so tests never read
    real caches the ingestor may have written locally (data/*.json).
    Also replace the default GasClient with a no-op so tests without an injected
    gas stub never hit the network."""
    from config.config import settings
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "_bw_isolated.json"), raising=False)
    monkeypatch.setattr(settings, "ACI_INCENTIVES_CACHE", str(tmp_path / "_aci_isolated.json"), raising=False)
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(tmp_path / "_cats_isolated.json"), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "_gp_isolated.json"), raising=False)

    class _NoopGas:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def fetch_gas_prices(self, rpcs): return {}
        async def fetch_coin_prices(self, ids): return {}

    monkeypatch.setattr("services.pools.ingestor.GasClient", _NoopGas, raising=False)

    class _NoopGT:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def fetch_network_pools(self, network, page): return []

    async def _noop_refresh_gt_pools(self, ts):
        # No-op: don't touch dex_pools_snapshot at all when no gt= stub is injected.
        if self._gt is not None:
            # Real GT stub injected by the test — run the real method.
            from services.pools import ingestor as _ing_mod
            await _ing_mod.PoolsIngestor._refresh_gt_pools_real(self, ts)

    from services.pools import ingestor as _ing_mod
    _ing_mod.PoolsIngestor._refresh_gt_pools_real = _ing_mod.PoolsIngestor._refresh_gt_pools
    monkeypatch.setattr(_ing_mod.PoolsIngestor, "_refresh_gt_pools", _noop_refresh_gt_pools)
    monkeypatch.setattr("services.pools.ingestor.GeckoTerminalClient", _NoopGT, raising=False)
