import pytest

from db.sqlite_client import SqliteClient
from services.pools.ingestor import PoolsIngestor


class StubDefiLlama:
    categories: dict = {}
    def __init__(self, supply, borrow):
        self.supply, self.borrow = supply, borrow
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def fetch_pools_supply(self): return self.supply
    async def fetch_pools_borrow(self): return self.borrow
    async def fetch_protocol_categories(self): return self.categories


class StubMerkl:
    def __init__(self, opps): self.opps = opps
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def fetch_borrow_opportunities(self, max_pages=5): return self.opps
    async def fetch_supply_opportunities(self, max_pages=5): return []


@pytest.fixture
async def db(tmp_path):
    c = SqliteClient(db_path=str(tmp_path / "ing.db"))
    await c.connect()
    await c.apply_migrations()
    yield c
    await c.close()


def _supply_pool(uuid, chain, project, symbol, base=3.0, reward=0.0, tvl=10e6):
    return {
        "pool": uuid, "chain": chain, "project": project, "symbol": symbol,
        "apyBase": base, "apyReward": reward, "tvlUsd": tvl,
    }


def _borrow_pool(uuid, base=4.0, rebate=None, ltv=0.75, tsu=10e6, tbu=5e6):
    return {
        "pool": uuid, "apyBaseBorrow": base, "apyRewardBorrow": rebate,
        "ltv": ltv, "totalSupplyUsd": tsu, "totalBorrowUsd": tbu,
    }


def _merkl_opp(chain, proto, symbol, apr):
    return {
        "chain": {"name": chain}, "protocol": {"id": proto},
        "tokens": [{"symbol": symbol}], "action": "BORROW", "apr": apr,
    }


async def test_ingestor_full_pipeline_persists_filtered_pools(db):
    supply = [
        _supply_pool("u1", "BSC", "aave-v3", "USDC", base=2.6),
        _supply_pool("u2", "BSC", "aave-v3", "USDT", base=2.4),
        # $500k — above the new $10k dust floor, now KEPT
        _supply_pool("u3", "BSC", "aave-v3", "DAI", tvl=500_000),
        # non-stable -> filtered
        _supply_pool("u4", "BSC", "aave-v3", "WBNB"),
        # sub-$10k dust pool -> filtered
        _supply_pool("u5", "BSC", "aave-v3", "TUSD", tvl=5_000),
    ]
    borrow = [
        _borrow_pool("u1"), _borrow_pool("u2"), _borrow_pool("u3"),
        _borrow_pool("u4"), _borrow_pool("u5"),
    ]
    merkl = [_merkl_opp("Mantle", "aave", "USDC", 1.37)]  # won't match BSC pools

    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl(merkl))
    n = await ing.run_once(ts=1716800000)

    assert n == 3  # u1 + u2 + u3; u4 (not stable) and u5 (TVL < $10k dust) filtered
    rows = await db.fetch_all("SELECT pool_id, symbol FROM pools_snapshot ORDER BY pool_id")
    assert rows == [("u1", "USDC"), ("u2", "USDT"), ("u3", "DAI")]


async def test_ingestor_overlays_merkl_borrow_rebate(db):
    supply = [_supply_pool("m1", "Mantle", "aave-v3", "USDC", base=2.2)]
    borrow = [_borrow_pool("m1", base=3.31, rebate=None)]
    merkl = [_merkl_opp("Mantle", "aave", "USDC", 1.37)]

    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl(merkl))
    await ing.run_once(ts=1716800000)
    row = await db.fetch_one(
        "SELECT borrow_apr_base, borrow_apr_reward, reward_source FROM pools_snapshot WHERE pool_id=?",
        ("m1",),
    )
    base, rebate, src = row
    assert base == pytest.approx(3.31)
    assert rebate == pytest.approx(1.37)
    # Merkl provided the rebate -> reward_source records 'merkl' (not the defillama default)
    assert src == "merkl"


async def test_ingestor_flags_high_utilization(db):
    """spec 2b.B + 2b.J: util > 92% -> quality_flag = high_utilization."""
    supply = [_supply_pool("hu", "BSC", "aave-v3", "USDC")]
    borrow = [_borrow_pool("hu", tsu=10e6, tbu=9.5e6)]  # 95% util
    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl([]))
    await ing.run_once(ts=1716800000)
    flag = await db.fetch_one("SELECT quality_flag FROM pools_snapshot WHERE pool_id=?", ("hu",))
    assert flag == ("high_utilization",)


async def test_ingestor_keeps_tether_glyph_symbol(db):
    """USD₮ (Tether's ₮ glyph, U+20AE) normalizes to USDT and must be ingested, not dropped.
    The original symbol is preserved in storage for display."""
    supply = [_supply_pool("g1", "Celo", "aave-v3", "USD₮", base=0.64, tvl=2_000_000)]
    borrow = [_borrow_pool("g1", base=1.89)]
    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl([]))
    n = await ing.run_once(ts=1716800000)
    assert n == 1
    row = await db.fetch_one("SELECT symbol FROM pools_snapshot WHERE pool_id='g1'")
    assert row == ("USD₮",)   # original ticker kept for display, not rewritten to USDT


async def test_ingestor_keeps_celo_native_stables(db):
    """CUSD/CEUR (Mento Celo stables) + USDM (Mountain USD) are now in scope —
    they unlock moola-market and Aave Celo USDM that were silently dropped before
    (Paul coverage report, 09-jun). Exotic regional stables (CKES) stay out."""
    supply = [
        _supply_pool("c1", "Celo", "moola-market", "CUSD", base=0.5, tvl=560_000),
        _supply_pool("c2", "Celo", "moola-market", "CEUR", base=1.1, tvl=276_000),
        _supply_pool("c3", "Celo", "aave-v3", "USDM", base=2.47, tvl=96_000),
        _supply_pool("c4", "Celo", "uniswap-v3", "CKES", base=0.1, tvl=129_000),  # not listed -> dropped
    ]
    borrow = [_borrow_pool("c1"), _borrow_pool("c2"), _borrow_pool("c3"), _borrow_pool("c4")]
    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl([]))
    n = await ing.run_once(ts=1716800000)
    assert n == 3  # CUSD + CEUR + USDM kept; CKES (not a tracked stable) dropped
    rows = await db.fetch_all("SELECT symbol FROM pools_snapshot ORDER BY pool_id")
    assert rows == [("CUSD",), ("CEUR",), ("USDM",)]


async def test_ingestor_keeps_eurc(db):
    """EURC (Circle Euro Coin) — major EUR stablecoin on Aave across many chains,
    previously dropped because it wasn't a tracked symbol (sweep 09-jun)."""
    supply = [_supply_pool("eu1", "Base", "aave-v3", "EURC", base=1.82, tvl=10_000_000)]
    borrow = [_borrow_pool("eu1", base=3.0)]
    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl([]))
    n = await ing.run_once(ts=1716800000)
    assert n == 1
    assert await db.fetch_all("SELECT symbol FROM pools_snapshot") == [("EURC",)]


async def test_ingestor_flags_lav_uncertain_for_unknown_token_project(db):
    """A pool from an unknown project (no primary_reward in config/projects.json)
    or whose primary_reward isn't in lav_buckets.json should be flagged lav_uncertain=1."""
    supply = [
        _supply_pool("known", "BSC", "aave-v3", "USDC"),       # AAVE -> bucket A -> KNOWN
        _supply_pool("unknown", "Sui", "some-new-protocol", "USDC"),  # unknown project -> UNKNOWN
    ]
    borrow = [_borrow_pool("known"), _borrow_pool("unknown")]
    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl([]))
    await ing.run_once(ts=1716800000)

    known_flag = await db.fetch_one("SELECT lav_uncertain FROM pools_snapshot WHERE pool_id=?", ("known",))
    unknown_flag = await db.fetch_one("SELECT lav_uncertain FROM pools_snapshot WHERE pool_id=?", ("unknown",))
    assert known_flag == (0,)
    assert unknown_flag == (1,)


async def test_ingestor_keeps_eth_and_btc_class_pools(db):
    """ETH/BTC starting-capital classes are now in scope, alongside stablecoins."""
    supply = [
        _supply_pool("e1", "Arbitrum", "aave-v3", "WETH", base=2.0, tvl=5_000_000),
        _supply_pool("b1", "Avalanche", "aave-v3", "BTC.B", base=0.5, tvl=5_000_000),
        _supply_pool("x1", "BSC", "pancake", "CAKE", base=9.0, tvl=5_000_000),  # not a class -> dropped
    ]
    borrow = [_borrow_pool("e1"), _borrow_pool("b1"), _borrow_pool("x1")]
    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl([]))
    n = await ing.run_once(ts=1716800000)
    assert n == 2  # WETH + BTC.B kept; CAKE dropped
    rows = await db.fetch_all("SELECT symbol FROM pools_snapshot ORDER BY pool_id")
    assert rows == [("BTC.B",), ("WETH",)]


class StubBinance:
    def __init__(self, coins): self.coins = coins
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def fetch_capital_config(self): return self.coins


async def test_ingestor_writes_binance_withdraw_cache(db, tmp_path, monkeypatch):
    """Each tick fetches capital/config and writes data/binance_withdraw.json (class->chains)."""
    import json as _json
    from config.config import settings
    cache = tmp_path / "binance_withdraw.json"
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(cache), raising=False)
    supply = [_supply_pool("e1", "Arbitrum", "aave-v3", "WETH", tvl=5_000_000)]
    borrow = [_borrow_pool("e1")]
    coins = [{"coin": "ETH", "networkList": [
        {"network": "ARBITRUM", "withdrawEnable": True, "depositEnable": True}]}]
    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl([]), binance=StubBinance(coins))
    await ing.run_once(ts=1716800000)
    saved = _json.loads(cache.read_text())
    assert "Arbitrum" in saved["withdraw"]["ETH"]
    assert "Arbitrum" in saved["deposit"]["ETH"]


class StubBinanceExch(StubBinance):
    """StubBinance + the public spot/futures exchangeInfo asset lists."""
    def __init__(self, coins, spot, futures):
        super().__init__(coins)
        self.spot, self.futures = spot, futures
    async def fetch_spot_assets(self): return self.spot
    async def fetch_futures_assets(self): return self.futures


async def test_ingestor_caches_spot_and_futures_assets(db, tmp_path, monkeypatch):
    """The withdraw cache also carries Binance SPOT/FUTURES asset lists per tick."""
    import json as _json
    from config.config import settings
    cache = tmp_path / "binance_withdraw.json"
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(cache), raising=False)
    supply = [_supply_pool("e1", "Arbitrum", "aave-v3", "WETH", tvl=5_000_000)]
    ing = PoolsIngestor(db, StubDefiLlama(supply, [_borrow_pool("e1")]), StubMerkl([]),
                        binance=StubBinanceExch([], ["ETH", "SOL", "USDC"], ["ETH", "SOL"]))
    await ing.run_once(ts=1716800000)
    saved = _json.loads(cache.read_text())
    assert saved["spot"] == ["ETH", "SOL", "USDC"]
    assert saved["futures"] == ["ETH", "SOL"]


async def test_ingestor_spot_futures_last_known_good(db, tmp_path, monkeypatch):
    """Empty exchangeInfo fetch (outage / legacy stub without the methods) keeps the
    previous tick's spot/futures lists instead of wiping them."""
    import json as _json
    from config.config import settings
    cache = tmp_path / "binance_withdraw.json"
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(cache), raising=False)
    cache.write_text(_json.dumps({"withdraw": {}, "deposit": {}, "fees": {}, "mins": {},
                                  "coins": [], "spot": ["ETH"], "futures": ["ETH"]}))
    supply = [_supply_pool("e1", "Arbitrum", "aave-v3", "WETH", tvl=5_000_000)]
    ing = PoolsIngestor(db, StubDefiLlama(supply, [_borrow_pool("e1")]), StubMerkl([]),
                        binance=StubBinance([]))      # has NO fetch_spot_assets at all
    await ing.run_once(ts=1716800000)
    saved = _json.loads(cache.read_text())
    assert saved["spot"] == ["ETH"] and saved["futures"] == ["ETH"]


class StubMerklFull:
    """Stub with BOTH borrow and supply (LEND) opportunity lists."""
    def __init__(self, borrow_opps, supply_opps):
        self.borrow_opps, self.supply_opps = borrow_opps, supply_opps
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def fetch_borrow_opportunities(self, max_pages=5): return self.borrow_opps
    async def fetch_supply_opportunities(self, max_pages=5): return self.supply_opps


class StubAci:
    def __init__(self, payload): self.payload = payload
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def fetch_merit_aprs(self): return self.payload


async def test_ingestor_applies_supply_incentives_and_writes_aci_cache(db, tmp_path, monkeypatch):
    import json as _json
    from config.config import settings
    aci_cache = tmp_path / "aci.json"
    monkeypatch.setattr(settings, "ACI_INCENTIVES_CACHE", str(aci_cache), raising=False)
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)

    supply = [_supply_pool("w1", "Celo", "aave-v3", "WETH", base=0.02, tvl=2_000_000)]
    borrow = [_borrow_pool("w1")]
    aci_payload = {"currentAPR": {"actionsAPR": {
        "celo-supply-weth": 2.08, "self-celo-supply-weth": 2.08}}}
    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerklFull([], []),
                        binance=StubBinance([]), aci=StubAci(aci_payload))
    await ing.run_once(ts=1716800000)

    row = await db.fetch_one(
        "SELECT supply_apy_reward, reward_source FROM pools_snapshot WHERE pool_id='w1'")
    assert row[0] == pytest.approx(4.16)       # merit+self landed in the stored reward
    assert row[1] == "aci_merit"
    saved = _json.loads(aci_cache.read_text())
    assert saved["Celo|WETH"] == {"merit": 2.08, "self": 2.08}


async def test_ingestor_writes_protocol_categories_cache(db, tmp_path, monkeypatch):
    import json as _json
    from config.config import settings
    cache = tmp_path / "cats.json"
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(cache), raising=False)
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "ACI_INCENTIVES_CACHE", str(tmp_path / "aci.json"), raising=False)

    supply = [_supply_pool("p1", "Ethereum", "aave-v3", "USDC", base=3.0, tvl=5_000_000)]
    borrow = [_borrow_pool("p1")]
    dl = StubDefiLlama(supply, borrow)
    dl.categories = {"aave-v3": "Lending", "peapods-finance": "Yield"}
    ing = PoolsIngestor(db, dl, StubMerkl([]), binance=StubBinance([]))
    await ing.run_once(ts=1716800000)

    saved = _json.loads(cache.read_text())
    assert saved == {"aave-v3": "Lending", "peapods-finance": "Yield"}


async def test_ingestor_keeps_stale_categories_cache_on_empty_fetch(db, tmp_path, monkeypatch):
    import json as _json
    from config.config import settings
    cache = tmp_path / "cats.json"
    cache.write_text(_json.dumps({"aave-v3": "Lending"}))      # pre-existing cache
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(cache), raising=False)
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "ACI_INCENTIVES_CACHE", str(tmp_path / "aci.json"), raising=False)

    supply = [_supply_pool("p1", "Ethereum", "aave-v3", "USDC", base=3.0, tvl=5_000_000)]
    borrow = [_borrow_pool("p1")]
    dl = StubDefiLlama(supply, borrow)
    dl.categories = {}                                          # fetch failed / empty
    ing = PoolsIngestor(db, dl, StubMerkl([]), binance=StubBinance([]))
    await ing.run_once(ts=1716800000)

    saved = _json.loads(cache.read_text())
    assert saved == {"aave-v3": "Lending"}                     # stale kept, NOT clobbered


class StubGas:
    def __init__(self, prices_wei=None, coin_usd=None, fail=False):
        self.prices_wei = prices_wei or {}
        self.coin_usd = coin_usd or {}
        self.fail = fail
    async def __aenter__(self):
        if self.fail: raise RuntimeError("gas source down")
        return self
    async def __aexit__(self, *a): pass
    async def fetch_gas_prices(self, rpcs): return self.prices_wei
    async def fetch_coin_prices(self, ids): return self.coin_usd


async def test_ingestor_writes_fees_and_mins_into_withdraw_cache(db, tmp_path, monkeypatch):
    import json as _json
    from config.config import settings
    cache = tmp_path / "binance_withdraw.json"
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(cache), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
    coins = [{"coin": "USDT", "networkList": [
        {"network": "ARBITRUM", "withdrawEnable": True, "depositEnable": True,
         "withdrawFee": "0.1", "withdrawMin": "5"}]}]
    ing = PoolsIngestor(db, StubDefiLlama([_supply_pool("e1", "Arbitrum", "aave-v3", "USDT", tvl=5_000_000)],
                                          [_borrow_pool("e1")]),
                        StubMerkl([]), binance=StubBinance(coins), gas=StubGas())
    await ing.run_once(ts=1716800000)
    saved = _json.loads(cache.read_text())
    assert saved["fees"]["USDT"]["Arbitrum"] == 0.1
    assert saved["mins"]["USDT"]["Arbitrum"] == 5.0


async def test_ingestor_writes_gas_prices_cache(db, tmp_path, monkeypatch):
    import json as _json
    from config.config import settings
    gcache = tmp_path / "gas_prices.json"
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(gcache), raising=False)
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    gas = StubGas(prices_wei={"Base": int(0.006e9)},
                  coin_usd={"coingecko:ethereum": 1570.0, "coingecko:bitcoin": 65000.0})
    ing = PoolsIngestor(db, StubDefiLlama([_supply_pool("e1", "Base", "aave-v3", "USDC", tvl=5_000_000)],
                                          [_borrow_pool("e1")]),
                        StubMerkl([]), gas=gas)
    await ing.run_once(ts=1716800000)
    saved = _json.loads(gcache.read_text())
    base = saved["chains"]["Base"]
    assert base["usd_per_gas"] == pytest.approx(0.006e9 * 1570.0 / 1e18)
    assert base["stale"] is False
    # chain with no RPC result and no previous cache -> flat fallback, stale
    assert saved["chains"]["Tron"]["usd_per_gas"] is None
    assert saved["chains"]["Tron"]["flat_usd"] == 3.00
    assert saved["chains"]["Tron"]["stale"] is True
    assert saved["class_usd"]["USDC"] == 1.0
    assert saved["class_usd"]["ETH"] == 1570.0
    assert saved["fetched_at"] == 1716800000


async def test_ingestor_gas_failure_keeps_previous_cache(db, tmp_path, monkeypatch):
    import json as _json
    from config.config import settings
    gcache = tmp_path / "gas_prices.json"
    gcache.write_text(_json.dumps({"fetched_at": 1, "chains": {"Base": {
        "usd_per_gas": 1e-11, "flat_usd": 0.01, "stale": False}}, "class_usd": {"USDC": 1.0}}))
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(gcache), raising=False)
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    ing = PoolsIngestor(db, StubDefiLlama([_supply_pool("e1", "Base", "aave-v3", "USDC", tvl=5_000_000)],
                                          [_borrow_pool("e1")]),
                        StubMerkl([]), gas=StubGas(fail=True))
    await ing.run_once(ts=1716800000)               # must not raise
    saved = _json.loads(gcache.read_text())
    assert saved["chains"]["Base"]["usd_per_gas"] == 1e-11   # previous file untouched


async def test_ingestor_gas_partial_miss_carries_previous_entry_stale(db, tmp_path, monkeypatch):
    import json as _json
    from config.config import settings
    gcache = tmp_path / "gas_prices.json"
    gcache.write_text(_json.dumps({"fetched_at": 1, "chains": {"Base": {
        "usd_per_gas": 1e-11, "flat_usd": 0.01, "stale": False}}, "class_usd": {"USDC": 1.0}}))
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(gcache), raising=False)
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    # fetch succeeds globally but returns no price for Base -> carry prev entry, stale
    gas = StubGas(prices_wei={}, coin_usd={"coingecko:ethereum": 1570.0})
    ing = PoolsIngestor(db, StubDefiLlama([_supply_pool("e1", "Base", "aave-v3", "USDC", tvl=5_000_000)],
                                          [_borrow_pool("e1")]),
                        StubMerkl([]), gas=gas)
    await ing.run_once(ts=1716800000)
    saved = _json.loads(gcache.read_text())
    assert saved["chains"]["Base"]["usd_per_gas"] == 1e-11   # carried forward
    assert saved["chains"]["Base"]["stale"] is True
    assert saved["fetched_at"] == 1716800000                 # file WAS rewritten


async def test_ingestor_caches_full_binance_coin_list(db, tmp_path, monkeypatch):
    import json as _json
    from config.config import settings
    cache = tmp_path / "bw.json"
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(cache), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
    coins = [{"coin": "USDT", "networkList": []}, {"coin": "PEPE", "networkList": []}]
    ing = PoolsIngestor(db, StubDefiLlama([_supply_pool("e1", "Base", "aave-v3", "USDC", tvl=5e6)],
                                          [_borrow_pool("e1")]),
                        StubMerkl([]), binance=StubBinance(coins), gas=StubGas())
    await ing.run_once(ts=1716800000)
    saved = _json.loads(cache.read_text())
    assert saved["coins"] == ["PEPE", "USDT"]


def _dex_pool(uuid, chain, project, symbol, tvl=500_000, vol1=120_000, vol7=800_000,
              meta="0.3%", apy=12.5):
    return {"pool": uuid, "chain": chain, "project": project, "symbol": symbol,
            "tvlUsd": tvl, "volumeUsd1d": vol1, "volumeUsd7d": vol7,
            "poolMeta": meta, "apyBase": apy, "apyReward": None}


class StubDefiLlamaCats(StubDefiLlama):
    """StubDefiLlama with a per-instance protocol-categories dict."""
    def __init__(self, supply, borrow, cats):
        super().__init__(supply, borrow)
        self.categories = cats


async def test_ingestor_writes_dex_snapshot(db, tmp_path, monkeypatch):
    from config.config import settings
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(tmp_path / "pc.json"), raising=False)
    supply = [
        _supply_pool("l1", "Base", "aave-v3", "USDC", tvl=5e6),          # lending, NOT in dex table
        _dex_pool("d1", "Base", "uniswap-v3", "WETH-USDC"),
        _dex_pool("d2", "Solana", "raydium-amm", "SOL-FOO", meta="Standard - 4"),
        _dex_pool("d3", "Base", "uniswap-v3", "TINY-PAIR", tvl=5_000),   # under $10k floor
    ]
    cats = {"uniswap-v3": "Dexes", "raydium-amm": "Dexes", "aave-v3": "Lending"}
    coins = [{"coin": "ETH", "networkList": []}, {"coin": "USDC", "networkList": []},
             {"coin": "SOL", "networkList": []}]
    ing = PoolsIngestor(db, StubDefiLlamaCats(supply, [_borrow_pool("l1")], cats),
                        StubMerkl([]), binance=StubBinance(coins), gas=StubGas())
    await ing.run_once(ts=1716800000)
    rows = await db.fetch_all(
        "SELECT pool_id, pool_type, fee_pct, cex_match, volume_1d FROM dex_pools_snapshot ORDER BY pool_id")
    assert rows == [("d1", "CL", 0.3, "full", 120_000.0),
                    ("d2", "AMM", None, "partial", 120_000.0)]


async def test_dex_snapshot_replaced_per_tick_and_skipped_without_categories(db, tmp_path, monkeypatch):
    from config.config import settings
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(tmp_path / "pc.json"), raising=False)
    cats = {"uniswap-v3": "Dexes"}
    mk = lambda dex: StubDefiLlamaCats([_supply_pool("l1", "Base", "aave-v3", "USDC", tvl=5e6)] + dex,
                                       [_borrow_pool("l1")], cats)
    ing = PoolsIngestor(db, mk([_dex_pool("d1", "Base", "uniswap-v3", "WETH-USDC")]),
                        StubMerkl([]), gas=StubGas())
    await ing.run_once(ts=1)
    # tick 2: d1 vanished, d9 appeared -> table fully replaced
    ing2 = PoolsIngestor(db, mk([_dex_pool("d9", "Base", "uniswap-v3", "WBTC-USDC")]),
                         StubMerkl([]), gas=StubGas())
    await ing2.run_once(ts=2)
    rows = await db.fetch_all("SELECT pool_id FROM dex_pools_snapshot")
    assert rows == [("d9",)]
    # tick 3: categories empty -> step SKIPPED, previous table kept (fail-open)
    ing3 = PoolsIngestor(db, StubDefiLlamaCats([_dex_pool("dX", "Base", "uniswap-v3", "A-B")],
                                               [], {}),
                         StubMerkl([]), gas=StubGas())
    await ing3.run_once(ts=3)
    rows = await db.fetch_all("SELECT pool_id FROM dex_pools_snapshot")
    assert rows == [("d9",)]


async def test_dex_category_variant_spellings_accepted(db, tmp_path, monkeypatch):
    """dex_types.json accepts 'Dexes'/'Dexs'/'DEX' — guard the variant spellings."""
    from config.config import settings
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(tmp_path / "pc.json"), raising=False)
    ing = PoolsIngestor(db, StubDefiLlamaCats([_dex_pool("v1", "BSC", "pancakeswap-amm-v3", "WBNB-USDT")],
                                              [], {"pancakeswap-amm-v3": "Dexs"}),
                        StubMerkl([]), gas=StubGas())
    await ing.run_once(ts=1)
    rows = await db.fetch_all("SELECT pool_id, pool_type FROM dex_pools_snapshot")
    assert rows == [("v1", "CL")]


async def test_llama_dex_refresh_is_source_scoped(db, tmp_path, monkeypatch):
    """The DefiLlama dex step must only replace source='llama' rows — GT rows
    written by the other step survive a llama refresh."""
    from config.config import settings
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(tmp_path / "pc.json"), raising=False)
    # plant a GT row
    await db.execute(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, source, updated_at)"
        " VALUES ('gt:solana:X','Solana','meteora','SOL-USDC','AMM',NULL,5e6,1e6,NULL,NULL,'full','gt',1)")
    ing = PoolsIngestor(db, StubDefiLlamaCats([_dex_pool("d1", "Base", "uniswap-v3", "WETH-USDC")],
                                              [], {"uniswap-v3": "Dexes"}),
                        StubMerkl([]), gas=StubGas())
    await ing.run_once(ts=2)
    rows = await db.fetch_all("SELECT pool_id, source FROM dex_pools_snapshot ORDER BY pool_id")
    assert ("gt:solana:X", "gt") in rows           # GT row survived
    assert ("d1", "llama") in rows                 # llama row written with source


async def test_llama_dex_7d_accumulates_when_defillama_has_none(db, tmp_path, monkeypatch):
    """DefiLlama reports NO volumeUsd7d for some dex pools (e.g. every uniswap-v4).
    For those we accumulate the daily volume like GT: 7d starts at the 1-day volume
    and grows each tick. Pools that DO carry DefiLlama's 7d keep it (complete week)."""
    from config.config import settings
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(tmp_path / "pc.json"), raising=False)
    cats = {"uniswap-v4": "Dexes", "uniswap-v3": "Dexes"}
    DAY = 86400
    mk = lambda v1: StubDefiLlamaCats([
        _dex_pool("v4a", "Ethereum", "uniswap-v4", "WETH-USDC", vol1=v1, vol7=None),
        _dex_pool("v3a", "Base", "uniswap-v3", "WBTC-USDC", vol1=50_000, vol7=900_000),
    ], [], cats)
    # tick 1 (day 10): v4 has only today -> 7d == today's 1d; v3 keeps DefiLlama's 7d
    await PoolsIngestor(db, mk(100_000), StubMerkl([]), gas=StubGas()).run_once(ts=10 * DAY)
    rows = dict(await db.fetch_all("SELECT pool_id, volume_7d FROM dex_pools_snapshot WHERE source='llama'"))
    assert rows["v4a"] == 100_000.0                # accumulated partial (1 day)
    assert rows["v3a"] == 900_000.0                # DefiLlama's complete 7d kept
    # tick 2 (day 11): v4 accumulates -> day10 100k + day11 120k = 220k
    await PoolsIngestor(db, mk(120_000), StubMerkl([]), gas=StubGas()).run_once(ts=11 * DAY)
    rows = dict(await db.fetch_all("SELECT pool_id, volume_7d FROM dex_pools_snapshot WHERE source='llama'"))
    assert rows["v4a"] == 220_000.0                # accumulated across both days
    assert rows["v3a"] == 900_000.0


async def test_migration_adds_source_column_to_existing_db(tmp_path):
    """An existing DB created BEFORE the source column upgrades in place."""
    import aiosqlite
    path = str(tmp_path / "old.db")
    async with aiosqlite.connect(path) as conn:    # simulate a pre-upgrade table
        await conn.execute("""CREATE TABLE dex_pools_snapshot (
            pool_id TEXT PRIMARY KEY, chain TEXT NOT NULL, project TEXT NOT NULL,
            symbol TEXT NOT NULL, pool_type TEXT NOT NULL, fee_pct REAL,
            tvl_usd REAL NOT NULL, volume_1d REAL, volume_7d REAL, apy_base REAL,
            cex_match TEXT NOT NULL, updated_at INTEGER NOT NULL)""")
        await conn.commit()
    c = SqliteClient(db_path=path)
    await c.connect()
    await c.apply_migrations()                     # must not raise; must add the column
    await c.execute(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, cex_match, updated_at) VALUES ('p','C','x','A-B','?',NULL,1e5,'full',1)")
    row = await c.fetch_one("SELECT source FROM dex_pools_snapshot WHERE pool_id='p'")
    assert row == ("llama",)                       # default applied
    await c.apply_migrations()                     # idempotent: second run no error
    await c.close()


def _gt_raw(dex, name, reserve, vol, addr):
    return {"attributes": {"name": name, "address": addr, "reserve_in_usd": reserve,
                           "volume_usd": {"h24": vol}},
            "relationships": {"dex": {"data": {"id": dex}}}}


def _ohlcv(*vols):
    """newest-first daily candles [ts,o,h,l,c,volume] from a list of volumes."""
    return [[100 - i, 1, 1, 1, 1, float(v)] for i, v in enumerate(vols)]


class StubGT:
    """pages: {network: [page1_list, page2_list, ...]}; raises like the real client."""
    def __init__(self, pages, rate_limited_on=None, ohlcv=None, ohlcv_raise=None):
        self.pages = pages
        self.rate_limited_on = rate_limited_on or set()   # {(network, page)}
        self.calls = []
        self.ohlcv = ohlcv or {}            # {address: candle list}
        self.ohlcv_raise = set(ohlcv_raise or [])
        self.ohlcv_calls = []
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def fetch_network_pools(self, network, page):
        from sources.geckoterminal.client import RateLimited
        self.calls.append((network, page))
        if (network, page) in self.rate_limited_on:
            self.rate_limited_on.discard((network, page))   # succeed on retry
            raise RateLimited(network)
        plist = self.pages.get(network, [])
        return plist[page - 1] if page <= len(plist) else []
    async def fetch_pool_ohlcv_day(self, network, address, limit=7):
        from sources.geckoterminal.client import RateLimited
        self.ohlcv_calls.append((network, address))
        if address in self.ohlcv_raise:
            raise RateLimited(network)
        return self.ohlcv.get(address, [])


def _gt_settings(monkeypatch, tmp_path):
    from config.config import settings
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(tmp_path / "pc.json"), raising=False)
    monkeypatch.setattr("services.pools.ingestor.GT_SLEEP_S", 0, raising=False)
    monkeypatch.setattr("services.pools.ingestor.GT_BACKOFF_S", 0, raising=False)
    monkeypatch.setattr("services.pools.ingestor.GT_OHLCV_BACKOFF_S", 0, raising=False)


async def test_gt_step_filters_dedups_and_writes(db, tmp_path, monkeypatch):
    _gt_settings(monkeypatch, tmp_path)
    pages = {"solana": [[
        _gt_raw("pumpswap", "SPCX / SOL", "0.0005", "100000000", "JUNK"),       # wash -> liq floor
        _gt_raw("orca", "SOL / USDC", "5000000", "9000000", "ORCA1"),           # covered family -> dedup
        _gt_raw("near-intents", "USDC / USDT", "1000000", "500000", "NI1"),     # excluded venue
        _gt_raw("meteora-damm-v2", "SOL / USDC", "231704", "1058761", "MET1"),  # KEEP
        _gt_raw("sunswap-v3", "USDT / WTRX 0.05%", "72994656", "60116019", "SUN1"),  # KEEP w/ fee
    ]]}
    ing = PoolsIngestor(db, StubDefiLlamaCats([], [], {"x": "Lending"}),
                        StubMerkl([]), gas=StubGas(), gt=StubGT(pages))
    await ing.run_once(ts=10)
    rows = await db.fetch_all(
        "SELECT pool_id, project, symbol, fee_pct, pool_type, source FROM dex_pools_snapshot ORDER BY pool_id")
    assert rows == [
        ("gt:solana:MET1", "meteora-damm-v2", "SOL-USDC", None, "AMM", "gt"),
        ("gt:solana:SUN1", "sunswap-v3", "USDT-WTRX", 0.05, "CL", "gt"),
    ]


async def test_gt_early_stop_and_rate_limit_backoff(db, tmp_path, monkeypatch):
    _gt_settings(monkeypatch, tmp_path)
    big = [_gt_raw("meteora", f"T{i} / SOL", "50000", "2000000", f"A{i}") for i in range(3)]
    dead = [_gt_raw("meteora", "DUST / SOL", "50000", "500", "DUSTY")]   # whole page < vol_stop
    pages = {"solana": [big, dead, big]}            # page 3 must never be fetched
    gt = StubGT(pages, rate_limited_on={("solana", 1)})   # 429 once, then OK
    ing = PoolsIngestor(db, StubDefiLlamaCats([], [], {"x": "Lending"}),
                        StubMerkl([]), gas=StubGas(), gt=gt)
    await ing.run_once(ts=11)
    assert gt.calls.count(("solana", 1)) == 2       # 429 -> backoff -> retry succeeded
    assert ("solana", 3) not in gt.calls            # early-stop after the dead page
    n, = await db.fetch_one("SELECT COUNT(*) FROM dex_pools_snapshot WHERE source='gt'")
    assert n == 4                                   # 3 big + 1 dust-page pool (liq>=10k kept)


async def test_gt_failure_keeps_llama_rows_and_audit_warns(db, tmp_path, monkeypatch, caplog):
    _gt_settings(monkeypatch, tmp_path)
    # llama side writes foodex on Solana; GT side brings foodex-base same pair ->
    # family list doesn't know 'foodex' -> kept -> AUDIT warning (map stale)
    pages = {"solana": [[_gt_raw("foodex-base", "WETH / USDC 0.3%", "200000", "1000000", "FOO1")]]}
    ing = PoolsIngestor(db, StubDefiLlamaCats(
                            [_dex_pool("L1", "Solana", "foodex", "WETH-USDC")], [],
                            {"foodex": "Dexes"}),
                        StubMerkl([]), gas=StubGas(), gt=StubGT(pages))
    import logging
    with caplog.at_level(logging.WARNING):
        await ing.run_once(ts=12)
    assert any("dedup map" in r.message for r in caplog.records)
    rows = await db.fetch_all("SELECT pool_id FROM dex_pools_snapshot ORDER BY pool_id")
    assert rows == [("L1",), ("gt:solana:FOO1",)]   # both present (audit warns, never blocks)


async def test_gt_total_outage_keeps_previous_gt_rows(db, tmp_path, monkeypatch):
    """All networks failing must not wipe the previous tick's GT rows (last-known-good)."""
    _gt_settings(monkeypatch, tmp_path)
    await db.execute(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, source, updated_at)"
        " VALUES ('gt:solana:OLD','Solana','meteora','SOL-USDC','AMM',NULL,5e6,1e6,NULL,NULL,'full','gt',1)")
    ing = PoolsIngestor(db, StubDefiLlamaCats([], [], {"x": "Lending"}),
                        StubMerkl([]), gas=StubGas(), gt=StubGT({}))   # every network empty
    await ing.run_once(ts=99)
    rows = await db.fetch_all("SELECT pool_id FROM dex_pools_snapshot WHERE source='gt'")
    assert rows == [("gt:solana:OLD",)]


async def test_gt_time_budget_stops_crawl_keeps_partial_semantics(db, tmp_path, monkeypatch, caplog):
    """A sustained 429 storm must delay, not devour, the tick: budget 0 -> no calls,
    warning logged, previous GT rows preserved (empty crawl -> last-known-good)."""
    _gt_settings(monkeypatch, tmp_path)
    monkeypatch.setattr("services.pools.ingestor.GT_TIME_BUDGET_S", -1, raising=False)
    await db.execute(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, source, updated_at)"
        " VALUES ('gt:solana:OLD','Solana','meteora','SOL-USDC','AMM',NULL,5e6,1e6,NULL,NULL,'full','gt',1)")
    gt = StubGT({"solana": [[_gt_raw("meteora", "X / SOL", "50000", "2000000", "NEW1")]]})
    ing = PoolsIngestor(db, StubDefiLlamaCats([], [], {"x": "Lending"}),
                        StubMerkl([]), gas=StubGas(), gt=gt)
    import logging
    with caplog.at_level(logging.WARNING):
        await ing.run_once(ts=50)
    assert gt.calls == []                                  # budget hit before any fetch
    assert any("time budget" in r.message for r in caplog.records)
    rows = await db.fetch_all("SELECT pool_id FROM dex_pools_snapshot WHERE source='gt'")
    assert rows == [("gt:solana:OLD",)]                    # last-known-good kept


async def test_gt_same_pool_on_two_pages_dedupes_before_insert(db, tmp_path, monkeypatch):
    """GT pagination is not a stable snapshot — a pool can ride a page boundary and
    appear twice (live PK violation, 12-jun). First occurrence wins, insert succeeds."""
    _gt_settings(monkeypatch, tmp_path)
    dup1 = _gt_raw("meteora", "SOL / USDC", "500000", "9000000", "SAMEPOOL")
    dup2 = _gt_raw("meteora", "SOL / USDC", "500001", "8999999", "SAMEPOOL")   # shifted page boundary
    other = _gt_raw("meteora", "X / SOL", "50000", "2000000", "OTHER")
    pages = {"solana": [[dup1, other], [dup2]]}
    ing = PoolsIngestor(db, StubDefiLlamaCats([], [], {"x": "Lending"}),
                        StubMerkl([]), gas=StubGas(), gt=StubGT(pages))
    await ing.run_once(ts=77)                       # must not raise IntegrityError
    rows = await db.fetch_all(
        "SELECT pool_id, tvl_usd FROM dex_pools_snapshot WHERE source='gt' ORDER BY pool_id")
    assert rows == [("gt:solana:OTHER", 50000.0), ("gt:solana:SAMEPOOL", 500000.0)]  # first kept


def _day_candles(*day_vols):
    """OHLCV daily candles [ts,o,h,l,c,volume] at real UTC-day boundaries, newest
    first. day_vols = [(day_index, volume), ...]."""
    return [[d * 86400, 1, 1, 1, 1, float(v)] for d, v in day_vols]


async def test_gt_7d_seeds_then_accumulates_free(db, tmp_path, monkeypatch):
    """The GT pools API has no 7d, so we seed a pool's daily history once via OHLCV
    then ACCUMULATE the crawl's 24h each tick (zero extra API). 7d = sum of the days
    on hand. Second tick must NOT call OHLCV again."""
    _gt_settings(monkeypatch, tmp_path)
    DAY = 86400
    # ---- tick 1 (today = day 10): new pool P, h24=1000; OHLCV seeds days 4..10.
    # crawl h24 for P is 1000 (the _gt_raw vol arg); the seed's day-10 candle is IGNORED
    pages1 = {"solana": [[_gt_raw("meteora", "P / SOL", "2000000", "1000", "P")]]}
    gt = StubGT(pages1, ohlcv={"P": _day_candles((10, 10), (9, 9), (8, 8), (7, 7), (6, 6), (5, 5), (4, 4))})
    ing = PoolsIngestor(db, StubDefiLlamaCats([], [], {"x": "Lending"}),
                        StubMerkl([]), gas=StubGas(), gt=gt)
    await ing.run_once(ts=10 * DAY)
    row = await db.fetch_one("SELECT volume_7d FROM dex_pools_snapshot WHERE pool_id='gt:solana:P'")
    # days 4..10 = 4+5+6+7+8+9 + today's live h24 1000 (day-10 candle ignored) = 1039
    assert row == (1039.0,)
    assert ("solana", "P") in gt.ohlcv_calls          # seeded once

    # ---- tick 2 (today = day 11): h24=2000; already has 7 days -> NO OHLCV ----
    gt2 = StubGT({"solana": [[_gt_raw("meteora", "P / SOL", "2000000", "2000", "P")]]},
                 ohlcv={"P": _day_candles((11, 999))})   # used only if (wrongly) re-seeded
    ing2 = PoolsIngestor(db, StubDefiLlamaCats([], [], {"x": "Lending"}),
                         StubMerkl([]), gas=StubGas(), gt=gt2)
    await ing2.run_once(ts=11 * DAY)
    row = await db.fetch_one("SELECT volume_7d FROM dex_pools_snapshot WHERE pool_id='gt:solana:P'")
    # window day>4 = days 5..11: 5+6+7+8+9 + day10=1000 + day11 live h24 2000 = 3035
    assert row == (3035.0,)
    assert gt2.ohlcv_calls == []                       # accumulation is free — no re-seed


async def test_gt_7d_partial_history_shown(db, tmp_path, monkeypatch):
    """A pool recorded but not yet seeded (only today's day) SHOWS its partial sum in
    volume_7d and accumulates toward the full week over the next ticks — it is no
    longer left blank until day 7."""
    _gt_settings(monkeypatch, tmp_path)
    monkeypatch.setattr("services.pools.ingestor.GT_OHLCV_BUDGET_S", 0, raising=False)  # no seeding
    pages = {"solana": [[_gt_raw("meteora", "P / SOL", "2000000", "1000", "P")]]}
    gt = StubGT(pages, ohlcv={"P": _day_candles((1, 1))})
    ing = PoolsIngestor(db, StubDefiLlamaCats([], [], {"x": "Lending"}),
                        StubMerkl([]), gas=StubGas(), gt=gt)
    await ing.run_once(ts=10 * 86400)
    row = await db.fetch_one("SELECT volume_7d FROM dex_pools_snapshot WHERE pool_id='gt:solana:P'")
    assert row == (1000.0,)                            # 1 day of history -> shown as a partial 7d
    assert gt.ohlcv_calls == []                        # budget 0 -> no seed attempted
    hist = await db.fetch_one("SELECT volume_usd FROM dex_pool_volume_daily WHERE pool_id='gt:solana:P'")
    assert hist == (1000.0,)                            # today's 24h recorded


async def test_gt_7d_seeds_highest_volume_first(db, tmp_path, monkeypatch):
    """Seeding is budget-bounded and ordered by VOLUME desc — the top of the user's
    volume-sorted list (e.g. magma) gets its history before low-volume pools."""
    _gt_settings(monkeypatch, tmp_path)
    monkeypatch.setattr("services.pools.ingestor.GT_OHLCV_TOP_N", 1, raising=False)
    pages = {"solana": [[
        _gt_raw("meteora", "HV / SOL", "1000000", "9000000", "HV"),   # high vol -> seeded
        _gt_raw("meteora", "LV / SOL", "9000000", "1000000", "LV"),   # low vol -> not this tick
    ]]}
    full = _day_candles((10, 10), (9, 9), (8, 8), (7, 7), (6, 6), (5, 5), (4, 4))
    gt = StubGT(pages, ohlcv={"HV": full, "LV": full})
    ing = PoolsIngestor(db, StubDefiLlamaCats([], [], {"x": "Lending"}),
                        StubMerkl([]), gas=StubGas(), gt=gt)
    await ing.run_once(ts=10 * 86400)
    assert ("solana", "HV") in gt.ohlcv_calls
    assert ("solana", "LV") not in gt.ohlcv_calls      # budget 1 -> only the higher-volume pool
    rows = dict(await db.fetch_all(
        "SELECT pool_id, volume_7d FROM dex_pools_snapshot WHERE source='gt'"))
    assert rows["gt:solana:HV"] is not None            # seeded -> full 7d
    assert rows["gt:solana:LV"] == 1000000.0           # not seeded yet -> shows its 1-day partial


class StubOnchain:
    """Minimal OnchainClient stub: async-context-manager, returns a fixed fee dict."""
    def __init__(self, fee_map):
        self.fee_map = fee_map   # {pool_id: float}
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def fetch_fees(self, rpcs, calls): return dict(self.fee_map)


async def test_enrich_dex_fees_carry_forward(db, tmp_path, monkeypatch):
    """_enrich_dex_fees must carry the last-known on-chain fee forward when
    the eth_call fails on a subsequent tick (RPC outage / transient failure).

    Scenario:
      - tick 1: fetch_fees returns {pool_id: 0.01} -> fee_pct written; cache written
      - tick 2: DELETE+INSERT resets fee_pct to NULL (mimics real snapshot refresh);
                fetch_fees returns {} (simulated failure) -> carry-forward from cache
                -> fee_pct must be 0.01, NOT None
    """
    import json as _json
    from config.config import settings

    # Temp paths for both caches
    addrs_cache = tmp_path / "gt_pool_addrs.json"
    fees_cache = tmp_path / "dex_onchain_fees.json"
    monkeypatch.setattr(settings, "GT_POOL_ADDRS_CACHE", str(addrs_cache), raising=False)
    monkeypatch.setattr(settings, "DEX_ONCHAIN_FEES_CACHE", str(fees_cache), raising=False)

    pool_id = "some-llama-uuid-camelot"
    chain = "Arbitrum"
    project = "camelot-v3"
    symbol = "USDC-WETH"
    # Address entry: key = "{chain}|{NORMSYM}|{project}", value = [address, ...]
    addrs_cache.write_text(_json.dumps({
        f"{chain}|{symbol.upper()}|{project}": ["0xCAMEL0TPOOL000000000000000000000000000001"]
    }))

    async def _seed_row(fee=None):
        await db.execute("DELETE FROM dex_pools_snapshot WHERE pool_id=?", (pool_id,))
        await db.execute(
            "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
            " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, source, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pool_id, chain, project, symbol, "CL", fee, 500_000, None, None, None, "partial", "llama", 1))

    ing = PoolsIngestor(db, onchain=StubOnchain({pool_id: 0.01}))

    # ---- tick 1: successful read ----
    await _seed_row(fee=None)
    await ing._enrich_dex_fees(ts=1000)
    row = await db.fetch_one("SELECT fee_pct FROM dex_pools_snapshot WHERE pool_id=?", (pool_id,))
    assert row == (0.01,), f"tick 1: expected fee_pct=0.01, got {row}"
    saved = _json.loads(fees_cache.read_text())
    assert saved == {pool_id: 0.01}, "cache must contain the fresh fee after tick 1"

    # ---- tick 2: DELETE+INSERT wipes fee_pct (as the real refresh does); RPC fails ----
    await _seed_row(fee=None)          # simulate the snapshot DELETE+INSERT
    ing2 = PoolsIngestor(db, onchain=StubOnchain({}))   # fetch_fees returns {} (RPC failure)
    await ing2._enrich_dex_fees(ts=2000)
    row2 = await db.fetch_one("SELECT fee_pct FROM dex_pools_snapshot WHERE pool_id=?", (pool_id,))
    assert row2 == (0.01,), f"tick 2: carry-forward failed — expected 0.01, got {row2}"


async def test_ingestor_caches_protocol_volumes_for_dex_projects(db, tmp_path, monkeypatch):
    """overview/dexs protocol volumes resolved to OUR project slugs, cached per tick."""
    import json as _json
    from config.config import settings
    _gt_settings(monkeypatch, tmp_path)
    cache = tmp_path / "dpv.json"
    monkeypatch.setattr(settings, "DEX_PROTOCOL_VOLUMES_CACHE", str(cache), raising=False)

    class StubDLVol(StubDefiLlamaCats):
        async def fetch_dex_volumes(self):
            return [{"name": "Uniswap V3", "total24h": 631000000, "total7d": 4200000000},
                    {"name": "DeDust", "total24h": 920857}]

    ing = PoolsIngestor(db, StubDLVol([_dex_pool("d1", "Base", "uniswap-v3", "WETH-USDC")],
                                      [], {"uniswap-v3": "Dexes"}),
                        StubMerkl([]), gas=StubGas())
    await ing.run_once(ts=5)
    saved = _json.loads(cache.read_text())
    assert saved["uniswap-v3"] == {"d1": 631000000, "d7": 4200000000}  # resolved to our slug
    assert "dedust" not in saved                   # dedust has no rows this tick -> not resolved


async def test_ingestor_records_strategy_history(db):
    """Each tick writes one strategy_history row with the best spread per strategy."""
    supply = [
        _supply_pool("a", "BSC", "venus-core-pool", "USDT", base=2.0),
        _supply_pool("b", "BSC", "aave-v3",         "USDC", base=8.0),  # high passive
    ]
    borrow = [_borrow_pool("a", base=3.0), _borrow_pool("b", base=3.0)]
    ing = PoolsIngestor(db, StubDefiLlama(supply, borrow), StubMerkl([]))
    ts = 1716800000
    await ing.run_once(ts=ts)

    row = await db.fetch_one(
        "SELECT ts, best_passive_apy, reward_active_pools FROM strategy_history WHERE ts=?", (ts,))
    assert row is not None
    assert row[0] == ts
    # best passive should be the 8% pool (aave USDC); >= 8 (reward 0 here)
    assert row[1] >= 7.9
    assert row[2] == 0   # no rewards in this fixture
