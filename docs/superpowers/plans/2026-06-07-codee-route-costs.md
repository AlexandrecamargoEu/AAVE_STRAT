# Codee Route Execution Costs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Compute the real one-time USD cost of executing every route leg (gas + Binance withdrawFee, entry + mirrored exit), surface it per route with a per-leg breakdown, and derive dynamic viability (min executable capital from `withdrawMin`, payback/drag recalculated client-side from an editable capital field) in a full-width expandable panel per route.

**Architecture:** Spec `docs/superpowers/specs/2026-06-07-codee-route-costs-design.md`. Three layers: (1) ingestion — extend the per-tick Binance parse with `withdrawFee`/`withdrawMin`, add a gas source (public JSON-RPC `eth_gasPrice`, Ethereum = p75 of `eth_feeHistory`, native prices via `coins.llama.fi`), cache both to `data/` last-known-good; (2) a 100% pure `services/routes/costs.py` (analyzer twin) that maps a path + cost tables to a per-leg `RouteCost`; (3) additive API fields + an expandable panel in the VT frontend, all capital arithmetic client-side JS. **Capital is Binance-centric:** routes start with a Binance withdrawal to chain0 (fee, fraction 1.0) and end transferring back to Binance.

**Tech Stack:** Python 3.13, aiohttp, FastAPI/pydantic, pytest (offline fixtures), vanilla JS in `web/index.html`.

**Where:** Primary implementation in `F:/codefee/Volume_tracker` (paths `codee/...`), branch `codee-route-costs` from `main`. Mirror backend+tests to `F:/codefee/AAVE_STRAT` (same paths without the `codee/` prefix and without the `codee.` import prefix), branch from `master`. Test cmd (Bash, from VT root): `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/ -q`.

**Scope cut (YAGNI, per spec scope order):** Multi-Hop + Passive get cost fields/panel. The Cross-Chain tab is EXCLUDED from this plan — its routes are subsumed by 2-hop multi-hop routes, and modeling its two-sided collateral cost is speculative. Phase-2 knob.

**Validated numbers used throughout (from `scripts/poc_route_costs.py`, 06–07 jun):** gas units — approve 55k, supply 160k, borrow 300k, repay 300k, withdraw 160k, ERC-20 transfer 65k. Fees in coin units (USDT→ETH 0.4, USDC→Base 0.2…), mins (USDT/USDC = 5).

---

### Task 1: Config — `gas.json`, settings, loader, refresh `chains.json`

**Files:**
- Create: `codee/config/gas.json`
- Modify: `codee/config/config.py` (add `GAS_PRICES_CACHE` setting + `load_gas_config()`)
- Modify: `codee/config/chains.json` (refresh stale `gas_per_tx`; values become the non-EVM/last-resort flat layer)
- Test: `codee/tests/test_config.py`

- [ ] **Step 1: Write the failing test** — append to `codee/tests/test_config.py`:

```python
def test_load_gas_config_shape():
    from codee.config.config import load_gas_config
    cfg = load_gas_config()
    # gas units validated empirically against real Aave V3 receipts (PoC 06-jun)
    assert cfg["gas_units"]["supply"] == 160_000
    assert cfg["gas_units"]["borrow"] == 300_000
    assert set(cfg["gas_units"]) == {"approve", "supply", "borrow", "repay", "withdraw", "transfer"}
    # every RPC-covered chain has >= 2 fallback URLs and a native coin id
    for chain, urls in cfg["rpcs"].items():
        assert len(urls) >= 2, chain
        assert chain in cfg["native_coin"], chain
    # stables map to None (=$1), volatile classes map to a coingecko id
    assert cfg["class_coin"]["USDC"] is None
    assert cfg["class_coin"]["ETH"] == "coingecko:ethereum"
    assert cfg["class_coin"]["BTC"] == "coingecko:bitcoin"


def test_settings_has_gas_cache_path():
    from codee.config.config import settings
    assert settings.GAS_PRICES_CACHE.endswith("gas_prices.json")
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd F:/codefee/Volume_tracker && PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_config.py -q`
Expected: FAIL — `ImportError: cannot import name 'load_gas_config'`

- [ ] **Step 3: Create `codee/config/gas.json`** (RPCs validated live 06–07 jun; publicnode/drpc agreed to 4 decimals, llamarpc/ankr/cloudflare flaked):

```json
{
  "gas_units": {
    "approve": 55000, "supply": 160000, "borrow": 300000,
    "repay": 300000, "withdraw": 160000, "transfer": 65000
  },
  "rpcs": {
    "Ethereum":   ["https://ethereum-rpc.publicnode.com", "https://eth.drpc.org"],
    "Base":       ["https://mainnet.base.org", "https://base-rpc.publicnode.com"],
    "Arbitrum":   ["https://arb1.arbitrum.io/rpc", "https://arbitrum-one-rpc.publicnode.com"],
    "OP Mainnet": ["https://mainnet.optimism.io", "https://optimism-rpc.publicnode.com"],
    "BSC":        ["https://bsc-rpc.publicnode.com", "https://bsc-dataseed.binance.org"],
    "Polygon":    ["https://polygon-bor-rpc.publicnode.com", "https://polygon-rpc.com"],
    "Avalanche":  ["https://api.avax.network/ext/bc/C/rpc", "https://avalanche-c-chain-rpc.publicnode.com"],
    "Mantle":     ["https://rpc.mantle.xyz", "https://mantle-rpc.publicnode.com"],
    "Linea":      ["https://rpc.linea.build", "https://linea-rpc.publicnode.com"],
    "Scroll":     ["https://rpc.scroll.io", "https://scroll-rpc.publicnode.com"],
    "Sonic":      ["https://rpc.soniclabs.com", "https://sonic-rpc.publicnode.com"]
  },
  "native_coin": {
    "Ethereum": "coingecko:ethereum", "Base": "coingecko:ethereum",
    "Arbitrum": "coingecko:ethereum", "OP Mainnet": "coingecko:ethereum",
    "Linea": "coingecko:ethereum", "Scroll": "coingecko:ethereum",
    "BSC": "coingecko:binancecoin", "Polygon": "coingecko:polygon-ecosystem-token",
    "Avalanche": "coingecko:avalanche-2", "Mantle": "coingecko:mantle",
    "Sonic": "coingecko:sonic-3"
  },
  "class_coin": {
    "USDC": null, "USDT": null,
    "ETH": "coingecko:ethereum", "BTC": "coingecko:bitcoin"
  }
}
```

- [ ] **Step 4: Add setting + loader to `codee/config/config.py`** — in `Settings`, after `PROTOCOL_CATEGORIES_CACHE`:

```python
    GAS_PRICES_CACHE: str = str(CONFIG_DIR.parent / "data" / "gas_prices.json")
```

After `load_actionable_overrides()`:

```python
def load_gas_config() -> dict:
    return _load_json("gas.json")
```

- [ ] **Step 5: Refresh `codee/config/chains.json`** — replace the stale `gas_per_tx` values (measured 5–50× off in the PoC). These are now the LAST-RESORT flat per-tx layer (non-EVM chains / RPC down + no cache):

```json
{
  "default_excluded": false,
  "chains": {
    "BSC":         { "gas_per_tx": 0.01, "bridge_cost_usd": 0.29, "excluded": false },
    "Ethereum":    { "gas_per_tx": 0.10, "bridge_cost_usd": 1.00, "excluded": false },
    "Base":        { "gas_per_tx": 0.01, "bridge_cost_usd": 0.10, "excluded": false },
    "Arbitrum":    { "gas_per_tx": 0.01, "bridge_cost_usd": 0.10, "excluded": false },
    "Optimism":    { "gas_per_tx": 0.01, "bridge_cost_usd": 0.10, "excluded": false },
    "OP Mainnet":  { "gas_per_tx": 0.01, "bridge_cost_usd": 0.10, "excluded": false },
    "Polygon":     { "gas_per_tx": 0.01, "bridge_cost_usd": 0.10, "excluded": false },
    "Avalanche":   { "gas_per_tx": 0.01, "bridge_cost_usd": 0.10, "excluded": false },
    "Solana":      { "gas_per_tx": 0.005,"bridge_cost_usd": 0.10, "excluded": false },
    "Sui":         { "gas_per_tx": 0.01, "bridge_cost_usd": 0.50, "excluded": false },
    "Mantle":      { "gas_per_tx": 0.01, "bridge_cost_usd": null, "excluded": false },
    "Linea":       { "gas_per_tx": 0.01, "bridge_cost_usd": null, "excluded": false },
    "Scroll":      { "gas_per_tx": 0.01, "bridge_cost_usd": null, "excluded": false },
    "Tron":        { "gas_per_tx": 3.00, "bridge_cost_usd": 1.00, "excluded": false },
    "Sonic":       { "gas_per_tx": 0.01, "bridge_cost_usd": null, "excluded": false },
    "Plasma":      { "gas_per_tx": 0.01, "bridge_cost_usd": null, "excluded": false },
    "Canto":       { "gas_per_tx": 0.05, "bridge_cost_usd": null, "excluded": false }
  }
}
```

(`bridge_cost_usd` kept for now — the analyzer still reads it for the legacy `bridge_cost_usd` display field; it dies in Task 8 when the UI column flips to real cost.)

- [ ] **Step 6: Run tests — pass**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_config.py -q`
Expected: ALL PASS

- [ ] **Step 7: Commit**

```bash
git add codee/config/gas.json codee/config/config.py codee/config/chains.json codee/tests/test_config.py
git commit -m "costs-1: gas config (units validated vs real receipts, fallback RPCs) + refresh stale chains.json gas_per_tx"
```

---

### Task 2: Binance parse — `build_withdraw_fees` / `build_withdraw_mins`

**Files:**
- Modify: `codee/sources/binance/withdraw.py`
- Test: `codee/tests/test_binance_withdraw.py`

- [ ] **Step 1: Write the failing tests** — append to `codee/tests/test_binance_withdraw.py` (note: the existing `_coin` helper only sets `withdrawEnable`; add a richer one):

```python
from codee.sources.binance.withdraw import build_withdraw_fees, build_withdraw_mins

def _coin_fees(coin, nets):
    """nets: [(network, withdrawEnable, withdrawFee, withdrawMin)]"""
    return {"coin": coin, "networkList": [
        {"network": n, "withdrawEnable": en, "withdrawFee": str(f), "withdrawMin": str(m)}
        for n, en, f, m in nets]}

def test_build_fees_maps_enabled_networks_in_coin_units():
    raw = [
        _coin_fees("USDT", [("ETH", True, 0.4, 5), ("ARBITRUM", True, 0.1, 5), ("BSC", False, 0.01, 5)]),
        _coin_fees("ETH",  [("ARBITRUM", True, 0.00002, 0.0003)]),
        _coin_fees("DOGE", [("BSC", True, 1, 10)]),            # not a class -> ignored
    ]
    fees = build_withdraw_fees(raw, NETMAP, CLASSES)
    assert fees["USDT"] == {"Ethereum": 0.4, "Arbitrum": 0.1}   # BSC dropped (withdraw disabled)
    assert fees["ETH"] == {"Arbitrum": 0.00002}
    assert fees["USDC"] == {} and fees["BTC"] == {}

def test_build_mins_same_shape():
    raw = [_coin_fees("USDT", [("ETH", True, 0.4, 5), ("FANTOM", True, 1, 1)])]  # FANTOM unmapped
    mins = build_withdraw_mins(raw, NETMAP, CLASSES)
    assert mins["USDT"] == {"Ethereum": 5.0}

def test_fees_tolerate_missing_fields():
    raw = [{"coin": "USDT", "networkList": [{"network": "ETH", "withdrawEnable": True}]}]
    assert build_withdraw_fees(raw, NETMAP, CLASSES)["USDT"] == {}   # no fee field -> skipped
    assert build_withdraw_mins(raw, NETMAP, CLASSES)["USDT"] == {}
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_binance_withdraw.py -q`
Expected: FAIL — `ImportError: cannot import name 'build_withdraw_fees'`

- [ ] **Step 3: Implement** — append to `codee/sources/binance/withdraw.py`:

```python
def _build_withdraw_field(coin_list: list[dict], network_map: dict, classes: list[str],
                          field: str) -> dict[str, dict[str, float]]:
    """{class: {DefiLlama chain: float(field)}} for withdraw-ENABLED networks only.
    Values stay in COIN units (USD conversion happens at read time via class price).
    Missing/unparseable field -> network skipped (fail-open, never guess a cost)."""
    out: dict[str, dict[str, float]] = {c: {} for c in classes}
    wanted = set(classes)
    for c in coin_list:
        coin = c.get("coin")
        if coin not in wanted:
            continue
        for net in (c.get("networkList") or []):
            if not net.get("withdrawEnable"):
                continue
            chain = network_map.get(net.get("network"))
            if not chain or net.get(field) is None:
                continue
            try:
                out[coin][chain] = float(net[field])
            except (TypeError, ValueError):
                continue
    return out


def build_withdraw_fees(coin_list: list[dict], network_map: dict, classes: list[str]) -> dict[str, dict[str, float]]:
    """Binance withdrawFee per (class, chain), in coin units — the dominant route cost."""
    return _build_withdraw_field(coin_list, network_map, classes, "withdrawFee")


def build_withdraw_mins(coin_list: list[dict], network_map: dict, classes: list[str]) -> dict[str, dict[str, float]]:
    """Binance withdrawMin per (class, chain), in coin units — floors min executable capital."""
    return _build_withdraw_field(coin_list, network_map, classes, "withdrawMin")
```

- [ ] **Step 4: Run — pass**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_binance_withdraw.py -q`
Expected: ALL PASS

- [ ] **Step 5 (keyless fallback, spec §validation-4): public endpoint behind an env opt-in.** The signed endpoint stays primary (prod has keys). The public `bapi` endpoint (verified live, 871 coins, same fields) is for keyless local dev — **opt-in via env so every existing offline test stays untouched** (no creds + no flag = `[]`, exactly as today). Append to `codee/tests/test_binance_client.py`:

```python
async def test_public_fallback_used_only_when_opted_in(monkeypatch):
    sample = [{"coin": "USDT", "networkList": []}]
    async def fake_public(self): return sample
    monkeypatch.setattr(BinanceClient, "_fetch_public", fake_public)
    async with BinanceClient(api_key="", api_secret="", public_fallback=True) as c:
        assert await c.fetch_capital_config() == sample
    async with BinanceClient(api_key="", api_secret="") as c:    # default: off
        assert await c.fetch_capital_config() == []
```

Run to verify failure (`TypeError: unexpected keyword argument 'public_fallback'`), then implement in `codee/sources/binance/client.py`:

```python
PUBLIC_URL = "https://www.binance.com/bapi/capital/v1/public/capital/getNetworkCoinAll"
```

`__init__` gains a param (env-read keeps the file's no-config-import rule):

```python
    def __init__(self, api_key: str | None = None, api_secret: str | None = None,
                 session: aiohttp.ClientSession | None = None,
                 public_fallback: bool | None = None):
        ...existing body...
        self.public_fallback = (os.getenv("CODEE_BINANCE_PUBLIC_FALLBACK", "") == "1"
                                if public_fallback is None else public_fallback)
```

`fetch_capital_config` no-creds branch becomes:

```python
        if not self.api_key or not self.api_secret:
            if self.public_fallback:
                return await self._fetch_public()
            return []
```

New method:

```python
    async def _fetch_public(self) -> list[dict]:
        """UNOFFICIAL public mirror of capital/config (no key). Keyless-dev fallback
        only — env CODEE_BINANCE_PUBLIC_FALLBACK=1 or public_fallback=True opts in."""
        assert self._session is not None, "use as async context manager"
        try:
            async with self._session.get(PUBLIC_URL,
                                         headers={"User-Agent": "Mozilla/5.0"}) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
            out = data.get("data")
            return out if isinstance(out, list) else []
        except Exception:
            return []
```

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_binance_client.py -q` — ALL PASS (including the untouched existing no-creds test).

- [ ] **Step 6: Commit**

```bash
git add codee/sources/binance/withdraw.py codee/sources/binance/client.py codee/tests/test_binance_withdraw.py codee/tests/test_binance_client.py
git commit -m "costs-2: parse Binance withdrawFee/withdrawMin + opt-in keyless public fallback"
```

---

### Task 3: Gas source — `codee/sources/gas/client.py`

**Files:**
- Create: `codee/sources/gas/__init__.py` (empty)
- Create: `codee/sources/gas/client.py`
- Test: `codee/tests/test_gas_client.py` (new)

- [ ] **Step 1: Write the failing tests** — create `codee/tests/test_gas_client.py`. The pure feeHistory math is tested offline; the client's fallback logic is tested with a stub `_rpc`:

```python
import pytest
from codee.sources.gas.client import p75_plus_tip, GasClient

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
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_gas_client.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'codee.sources.gas'`

- [ ] **Step 3: Implement `codee/sources/gas/client.py`** (+ empty `__init__.py`):

```python
"""Per-chain gas price via public JSON-RPC + coin prices via DefiLlama.

HTTP-only (no signing, no wallet) per the sources-layer rule. Ethereum is the
only volatile-fee chain that matters (PoC 06-jun: p95 = 2.5x median intraday),
so it uses p75 of recent eth_feeHistory instead of spot eth_gasPrice; every
other chain's spot price is stable enough. Failures omit the chain — the
ingestor falls back to last-known-good (never guess a cost)."""
import asyncio
import json
import logging

import aiohttp

DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=15)
PRICES_URL = "https://coins.llama.fi/prices/current/"
FEEHISTORY_BLOCKS = 256
TIP_WEI = int(0.1e9)          # flat 0.1 gwei priority tip on top of p75 base fee

log = logging.getLogger("codee.gas")


def p75_plus_tip(fee_history: dict, tip_wei: int = TIP_WEI) -> int:
    """75th-percentile base fee (wei) of an eth_feeHistory result + a flat tip.
    Mirrors what an actually-included tx pays with margin (validated vs real
    receipts: effectiveGasPrice clustered between p50 and p95 of the window)."""
    fees = [int(x, 16) for x in (fee_history.get("baseFeePerGas") or [])]
    if not fees:
        raise ValueError("empty feeHistory")
    fees.sort()
    return fees[int(len(fees) * 0.75)] + tip_wei


class GasClient:
    def __init__(self, session: aiohttp.ClientSession | None = None):
        self._session = session
        self._owns_session = session is None

    async def __aenter__(self):
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=DEFAULT_TIMEOUT)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    async def _rpc(self, url: str, method: str, params: list):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        async with self._session.post(url, json=body) as resp:
            resp.raise_for_status()
            out = await resp.json(content_type=None)
        if "error" in out:
            raise RuntimeError(out["error"])
        return out["result"]

    async def _chain_price_wei(self, chain: str, urls: list[str]) -> int | None:
        for url in urls:
            try:
                if chain == "Ethereum":
                    fh = await self._rpc(url, "eth_feeHistory",
                                         [hex(FEEHISTORY_BLOCKS), "latest", []])
                    return p75_plus_tip(fh)
                return int(await self._rpc(url, "eth_gasPrice", []), 16)
            except Exception:
                log.warning("[gas] %s via %s failed, trying next RPC", chain, url)
        return None

    async def fetch_gas_prices(self, rpcs: dict[str, list[str]]) -> dict[str, int]:
        """{chain: gas price in WEI}. Chains whose every RPC failed are omitted."""
        results = await asyncio.gather(
            *(self._chain_price_wei(c, urls) for c, urls in rpcs.items()))
        return {c: w for c, w in zip(rpcs.keys(), results) if w is not None}

    async def fetch_coin_prices(self, coin_ids: list[str]) -> dict[str, float]:
        """{coingecko:<id>: usd} via DefiLlama. {} on failure (fail-open)."""
        if not coin_ids:
            return {}
        url = PRICES_URL + ",".join(sorted(set(coin_ids)))
        try:
            async with self._session.get(url) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
            return {k: v["price"] for k, v in (data.get("coins") or {}).items()
                    if v.get("price") is not None}
        except Exception:
            log.exception("[gas] coin price fetch failed")
            return {}
```

- [ ] **Step 4: Run — pass**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_gas_client.py -q`
Expected: ALL PASS

- [ ] **Step 5: Commit**

```bash
git add codee/sources/gas/ codee/tests/test_gas_client.py
git commit -m "costs-3: gas source — eth_gasPrice w/ RPC fallback, Ethereum p75 feeHistory, llama coin prices"
```

---

### Task 4: Ingestor — extended Binance cache + `gas_prices.json` (last-known-good)

**Files:**
- Modify: `codee/services/pools/ingestor.py`
- Test: `codee/tests/test_pools_ingestor.py`

- [ ] **Step 1: Write the failing tests** — append to `codee/tests/test_pools_ingestor.py` (reuse the existing `StubBinance`, `_supply_pool`, `_borrow_pool`, `StubDefiLlama`, `StubMerkl`):

```python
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
    from codee.config.config import settings
    cache = tmp_path / "binance_withdraw.json"
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(cache), raising=False)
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
    from codee.config.config import settings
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
    from codee.config.config import settings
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
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_pools_ingestor.py -q`
Expected: FAIL — `TypeError: PoolsIngestor.__init__() got an unexpected keyword argument 'gas'`

- [ ] **Step 3: Implement in `codee/services/pools/ingestor.py`**

Imports: add to the existing import block:

```python
from codee.config.config import load_gas_config           # extend the existing config import line
from codee.sources.binance.withdraw import build_withdrawable_chains, build_deposit_chains, build_withdraw_fees, build_withdraw_mins
from codee.sources.gas.client import GasClient
```

`__init__` gains `gas=None` → `self._gas = gas`.

In the Binance cache block of `run_once`, extend the written JSON:

```python
            wmap = build_withdrawable_chains(coins, networks, classes)
            dmap = build_deposit_chains(coins, networks, classes)
            fees = build_withdraw_fees(coins, networks, classes)
            mins = build_withdraw_mins(coins, networks, classes)
            cache_path = Path(settings.BINANCE_WITHDRAW_CACHE)
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps({
                "withdraw": {k: sorted(v) for k, v in wmap.items()},
                "deposit": {k: sorted(v) for k, v in dmap.items()},
                "fees": fees,
                "mins": mins,
            }))
```

After that block (before the ACI cache block), the gas block — whole-fetch failure keeps the previous file; per-chain failure carries the previous entry stale:

```python
        # Gas + coin prices -> data/gas_prices.json. Last-known-good: a failed fetch
        # never clobbers the previous cache; a missing chain carries its previous
        # entry forward marked stale (read side shows the cost, flags it).
        try:
            gcfg = load_gas_config()
            gas = self._gas or GasClient()
            async with gas:
                wei_map = await gas.fetch_gas_prices(gcfg["rpcs"])
                ids = sorted({i for i in gcfg["native_coin"].values()} |
                             {i for i in gcfg["class_coin"].values() if i})
                coin_usd = await gas.fetch_coin_prices(ids)
            prev: dict = {}
            try:
                prev = json.loads(Path(settings.GAS_PRICES_CACHE).read_text())
            except Exception:
                pass
            chains_cfg = load_chains()["chains"]
            out_chains: dict = {}
            for chain, ccfg in chains_cfg.items():
                wei = wei_map.get(chain)
                native = coin_usd.get(gcfg["native_coin"].get(chain, ""))
                if wei is not None and native is not None:
                    out_chains[chain] = {"usd_per_gas": wei * native / 1e18,
                                         "flat_usd": ccfg.get("gas_per_tx"), "stale": False}
                elif chain in (prev.get("chains") or {}):
                    entry = dict(prev["chains"][chain])
                    entry["stale"] = True
                    out_chains[chain] = entry
                else:
                    out_chains[chain] = {"usd_per_gas": None,
                                         "flat_usd": ccfg.get("gas_per_tx"), "stale": True}
            class_usd = {cls: (coin_usd.get(cid) if cid else 1.0)
                         for cls, cid in gcfg["class_coin"].items()}
            for cls, px in list(class_usd.items()):     # carry stale class prices forward
                if px is None:
                    class_usd[cls] = (prev.get("class_usd") or {}).get(cls)
            gpath = Path(settings.GAS_PRICES_CACHE)
            gpath.parent.mkdir(parents=True, exist_ok=True)
            gpath.write_text(json.dumps({"fetched_at": ts, "chains": out_chains,
                                         "class_usd": class_usd}))
        except Exception:
            log.exception("[Ingestor] gas price fetch failed (non-fatal)")
```

- [ ] **Step 4: Run ingestor tests + full suite — pass**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_pools_ingestor.py codee/tests/ -q`
Expected: ALL PASS (existing withdraw-cache test still passes — keys are additive)

- [ ] **Step 5: Commit**

```bash
git add codee/services/pools/ingestor.py codee/tests/test_pools_ingestor.py
git commit -m "costs-4: ingestor caches withdraw fees/mins + per-chain gas (last-known-good, stale-flagged)"
```

---

### Task 5: Analyzer — expose per-transition capital fractions

**Files:**
- Modify: `codee/services/routes/analyzer.py`
- Test: `codee/tests/test_analyzer_multihop.py`

- [ ] **Step 1: Write the failing test** — append to `codee/tests/test_analyzer_multihop.py`:

```python
def test_fractions_track_capital_moved_per_transition():
    paths = enumerate_multihop_paths(POOLS, WMAP, DMAP, COSTS, capital_class="USDC")
    two = [p for p in paths if p.hops == 2]
    assert two
    best = two[0]
    # ltv .80 - .05 buffer = .75 of capital is borrowed and moved at transition 1
    assert best.fractions == (pytest.approx(0.75),)
    assert len(best.fractions) == len(best.borrow_legs)
    ones = [p for p in paths if p.hops == 1]
    assert ones[0].fractions == ()
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_analyzer_multihop.py -q`
Expected: FAIL — `AttributeError: 'MultiHopPath' object has no attribute 'fractions'`

- [ ] **Step 3: Implement** — in `codee/services/routes/analyzer.py`:

`MultiHopPath` gains a field (after `borrow_legs`):

```python
    fractions: tuple = ()        # capital fraction moved at each transition (aligned w/ borrow_legs)
```

In `enumerate_multihop_paths`, thread the fraction through the beam state (state tuples gain one trailing element `fracs`):

- root frontier append: add `()` as the last element:
  `frontier.append((frozenset([nid]), (nid,), (chain, proj, pool), 1.0, sup, 0.0, float(pool.get("tvlUsd") or 0), cls, (sup,), (), ()))`
- loop unpack: `for visited, nodes, (chain, proj, pool), S, net, bridge, minliq, entry, sups, bors, fracs in frontier:`
- emit inside loop: `emitted.append(MultiHopPath(nodes, net, len(nodes), bridge, minliq, entry, sups, bors, fracs))`
- expansion append: last elements become `..., sups + (sup2,), bors + ((bsym, bor),), fracs + (d,)))`
- final deepest-level emit: `for _v, nodes, _last, _S, net, bridge, minliq, entry, sups, bors, fracs in frontier:` → `emitted.append(MultiHopPath(nodes, net, len(nodes), bridge, minliq, entry, sups, bors, fracs))`

(`d = S * r` is exactly the fraction of the initial capital borrowed and moved at that transition — already computed.)

- [ ] **Step 4: Run multihop + golden + full suite — pass**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_analyzer_multihop.py codee/tests/test_golden.py codee/tests/ -q`
Expected: ALL PASS (field is additive with a default)

- [ ] **Step 5: Commit**

```bash
git add codee/services/routes/analyzer.py codee/tests/test_analyzer_multihop.py
git commit -m "costs-5: MultiHopPath.fractions — capital share moved per transition (feeds cost + min-capital math)"
```

---

### Task 6: Pure cost engine — `codee/services/routes/costs.py`

**Files:**
- Create: `codee/services/routes/costs.py`
- Test: `codee/tests/test_route_costs.py` (new)

The heart of the feature. 100% pure — no I/O, no config loads, everything injected. Cost model (locked in spec): capital lives on Binance; **entry** = Binance→chain0 withdrawFee + approve+supply, then per transition: borrow → (cross-chain only: transfer to Binance + withdrawFee to dest) → approve+supply; **exit** mirrors in reverse: withdraw → (bridge back) → approve+repay, ending withdraw@chain0 + transfer back to Binance. Same-chain edges cost gas only. `min_capital = max(withdrawMin_usd / fraction)` over ALL bridge legs both directions (entry fraction 1.0).

- [ ] **Step 1: Write the failing tests** — create `codee/tests/test_route_costs.py`:

```python
import pytest
from codee.services.routes.costs import multihop_route_cost, passive_route_cost, RouteCost

# Hand-computable tables. usd_per_gas chosen so every tx is a round number:
# 1e-7 $/gas -> approve $0.0055, supply $0.016, borrow $0.03, repay $0.03,
#               withdraw $0.016, transfer $0.0065
UNITS = {"approve": 55_000, "supply": 160_000, "borrow": 300_000,
         "repay": 300_000, "withdraw": 160_000, "transfer": 65_000}
GAS = {"ChainA": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False},
       "ChainB": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False}}
FEES = {"USDC": {"ChainA": 0.5}, "ETH": {"ChainA": 0.0001, "ChainB": 0.0001}}
MINS = {"USDC": {"ChainA": 5.0}, "ETH": {"ChainA": 0.001, "ChainB": 0.001}}
CLASS_USD = {"USDC": 1.0, "USDT": 1.0, "ETH": 2000.0, "BTC": 65000.0}
ACLS = {"USDC": "USDC", "WETH": "ETH"}.get

NODES = (("ChainA", "aave-v3", "USDC"), ("ChainB", "lendle", "WETH"))
BORROWS = (("WETH", 2.0),)
FRACS = (0.75,)


def _rc(**over):
    kw = dict(nodes=NODES, borrows=BORROWS, fractions=FRACS, entry_class="USDC",
              units=UNITS, gas_table=GAS, fees=FEES, mins=MINS,
              class_usd=CLASS_USD, asset_class_fn=ACLS)
    kw.update(over)
    return multihop_route_cost(**kw)


def test_two_hop_cross_chain_hand_computed():
    rc = _rc()
    # ENTRY: fee USDC->A 0.5 | approve+supply A 0.0215 | borrow A 0.03
    #        transfer A 0.0065 | fee ETH->B 0.0001*2000=0.2 | approve+supply B 0.0215
    assert rc.entry_usd == pytest.approx(0.5 + 0.0215 + 0.03 + 0.0065 + 0.2 + 0.0215)
    # EXIT: withdraw B 0.016 | transfer B 0.0065 | fee ETH->A 0.2 |
    #       approve+repay A 0.0355 | withdraw A 0.016 | transfer A 0.0065
    assert rc.exit_usd == pytest.approx(0.016 + 0.0065 + 0.2 + 0.0355 + 0.016 + 0.0065)
    assert rc.cycle_usd == pytest.approx(rc.entry_usd + rc.exit_usd)
    # min capital: entry USDC->A 5/1.0=5 ; ETH bridges 0.001*2000/0.75 = 2.667 (x2)
    assert rc.min_capital_usd == pytest.approx(5.0)
    assert rc.stale is False
    kinds = [l.kind for l in rc.legs]
    assert kinds == ["bridge", "supply", "borrow", "transfer", "bridge", "supply",
                     "withdraw", "transfer", "bridge", "repay", "withdraw", "transfer"]


def test_same_chain_edge_is_gas_only():
    nodes = (("ChainA", "aave-v3", "USDC"), ("ChainA", "morpho", "WETH"))
    rc = _rc(nodes=nodes)
    # entry: fee USDC->A 0.5 + approve+supply 0.0215 + borrow 0.03 + approve+supply 0.0215
    assert rc.entry_usd == pytest.approx(0.5 + 0.0215 + 0.03 + 0.0215)
    # no ETH bridge legs at all; min capital = entry bridge only
    assert rc.min_capital_usd == pytest.approx(5.0)
    assert all(l.kind != "transfer" or l.detail.endswith("back to Binance")
               for l in rc.legs if l.kind == "transfer")
    assert sum(1 for l in rc.legs if l.kind == "bridge") == 1


def test_single_hop_passive_shape():
    rc = passive_route_cost("ChainA", "aave-v3", "USDC", units=UNITS, gas_table=GAS,
                            fees=FEES, mins=MINS, class_usd=CLASS_USD)
    assert rc.entry_usd == pytest.approx(0.5 + 0.0215)          # fee + approve+supply
    assert rc.exit_usd == pytest.approx(0.016 + 0.0065)          # withdraw + transfer back
    assert rc.min_capital_usd == pytest.approx(5.0)


def test_missing_fee_yields_none_totals_but_legs_remain():
    rc = _rc(fees={"USDC": {"ChainA": 0.5}},                     # no ETH fee anywhere
             mins={"USDC": {"ChainA": 5.0}})                     # no ETH min either
    assert rc.entry_usd is None and rc.cycle_usd is None
    assert rc.min_capital_usd is None                            # an unknown min -> honest None
    assert len(rc.legs) == 12                                    # breakdown still emitted


def test_missing_fee_with_known_mins_still_yields_min_capital():
    rc = _rc(fees={"USDC": {"ChainA": 0.5}})                     # fee gone, MINS complete
    assert rc.cycle_usd is None
    assert rc.min_capital_usd == pytest.approx(5.0)              # mins are independent of fees


def test_missing_gas_falls_back_to_flat_and_flags_stale():
    gas = {"ChainA": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False},
           "ChainB": {"usd_per_gas": None, "flat_usd": 0.02, "stale": True}}
    rc = _rc(gas_table=gas)
    assert rc.stale is True
    # ChainB approve+supply = 2 ops * flat 0.02 = 0.04
    supply_b = [l for l in rc.legs if l.kind == "supply" and l.chain == "ChainB"][0]
    assert supply_b.usd == pytest.approx(0.04)


def test_stale_gas_entry_flags_route():
    gas = {k: dict(v, stale=True) for k, v in GAS.items()}
    assert _rc(gas_table=gas).stale is True
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_route_costs.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'codee.services.routes.costs'`

- [ ] **Step 3: Implement `codee/services/routes/costs.py`**:

```python
"""Pure route execution-cost math. NO I/O. NO state. analyzer.py's twin.

Cost model (spec 2026-06-07): capital lives on Binance. Entry bridges it to
chain0 (withdrawFee, fraction 1.0), supplies, then per transition borrows and
either walks the asset across the street (same-chain edge: gas only) or round-
trips it through Binance (transfer + withdrawFee on the dest chain). Exit
mirrors everything in reverse and ends transferring the capital back to
Binance. Fees/mins arrive in COIN units; class_usd converts at read time.

min_capital = max(withdrawMin_usd / capital_fraction) over every bridge leg in
BOTH directions — the smallest capital Binance will physically move through
the whole cycle. Profitability is the client's job (payback/drag from an
editable capital — nothing static).
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class CostLeg:
    kind: str            # supply | borrow | bridge | transfer | repay | withdraw
    chain: str
    detail: str
    usd: float | None    # None = no data for this leg (fail-open, surfaced as "—")


@dataclass(frozen=True)
class RouteCost:
    entry_usd: float | None
    exit_usd: float | None
    cycle_usd: float | None
    min_capital_usd: float | None
    stale: bool
    legs: tuple


def _sum(legs) -> float | None:
    vals = [l.usd for l in legs]
    return None if any(v is None for v in vals) else sum(vals)


class _Builder:
    def __init__(self, units, gas_table, fees, mins, class_usd):
        self.units, self.gas, self.fees = units, gas_table, fees
        self.mins, self.class_usd = mins, class_usd
        self.legs: list[CostLeg] = []
        self.stale = False
        self.min_caps: list[float | None] = []

    def gas_leg(self, kind, chain, ops, detail):
        g = self.gas.get(chain) or {}
        upg = g.get("usd_per_gas")
        if upg is not None:
            usd = sum(self.units[o] for o in ops) * upg
            self.stale = self.stale or bool(g.get("stale"))
        elif g.get("flat_usd") is not None:
            usd = g["flat_usd"] * len(ops)      # flat per-tx fallback (non-EVM / RPC down)
            self.stale = True
        else:
            usd = None
            self.stale = True
        self.legs.append(CostLeg(kind, chain, detail, usd))

    def bridge_leg(self, cls, dest, frac, detail):
        fee = (self.fees.get(cls) or {}).get(dest)
        px = self.class_usd.get(cls)
        usd = fee * px if (fee is not None and px is not None) else None
        self.legs.append(CostLeg("bridge", dest, detail, usd))
        mn = (self.mins.get(cls) or {}).get(dest)
        self.min_caps.append(mn * px / frac if (mn is not None and px is not None) else None)


def multihop_route_cost(nodes, borrows, fractions, entry_class, *,
                        units, gas_table, fees, mins, class_usd, asset_class_fn) -> RouteCost:
    """nodes: ((chain, project, symbol), ...); borrows: ((symbol, apr), ...);
    fractions: capital share moved per transition (aligned with borrows)."""
    b = _Builder(units, gas_table, fees, mins, class_usd)
    c0, p0 = nodes[0][0], nodes[0][1]

    # ---- entry ----
    b.bridge_leg(entry_class, c0, 1.0, f"Binance→{c0} {entry_class} withdrawFee")
    b.gas_leg("supply", c0, ("approve", "supply"), f"approve+supply @ {p0}")
    for i, (bsym, _apr) in enumerate(borrows):
        src, sproj = nodes[i][0], nodes[i][1]
        dst, dproj = nodes[i + 1][0], nodes[i + 1][1]
        b.gas_leg("borrow", src, ("borrow",), f"borrow {bsym} @ {sproj}")
        if src != dst:
            bcls = asset_class_fn(bsym) or entry_class
            b.gas_leg("transfer", src, ("transfer",), f"send {bsym} to Binance")
            b.bridge_leg(bcls, dst, fractions[i], f"Binance→{dst} {bcls} withdrawFee")
        b.gas_leg("supply", dst, ("approve", "supply"), f"approve+supply @ {dproj}")
    n_entry = len(b.legs)

    # ---- exit (mirror) ----
    for i in range(len(borrows) - 1, -1, -1):
        bsym = borrows[i][0]
        src, sproj = nodes[i][0], nodes[i][1]
        dst, dproj = nodes[i + 1][0], nodes[i + 1][1]
        b.gas_leg("withdraw", dst, ("withdraw",), f"withdraw @ {dproj}")
        if src != dst:
            bcls = asset_class_fn(bsym) or entry_class
            b.gas_leg("transfer", dst, ("transfer",), f"send {bsym} to Binance")
            b.bridge_leg(bcls, src, fractions[i], f"Binance→{src} {bcls} withdrawFee")
        b.gas_leg("repay", src, ("approve", "repay"), f"approve+repay @ {sproj}")
    b.gas_leg("withdraw", c0, ("withdraw",), f"withdraw @ {p0}")
    b.gas_leg("transfer", c0, ("transfer",), f"send {entry_class} back to Binance")

    entry = _sum(b.legs[:n_entry])
    exit_ = _sum(b.legs[n_entry:])
    cycle = entry + exit_ if (entry is not None and exit_ is not None) else None
    mc = (None if (not b.min_caps or any(m is None for m in b.min_caps))
          else max(b.min_caps))
    return RouteCost(entry, exit_, cycle, mc, b.stale, tuple(b.legs))


def passive_route_cost(chain, project, entry_class, *,
                       units, gas_table, fees, mins, class_usd) -> RouteCost:
    """Single passive deposit: bridge in, approve+supply; exit: withdraw, send back."""
    b = _Builder(units, gas_table, fees, mins, class_usd)
    b.bridge_leg(entry_class, chain, 1.0, f"Binance→{chain} {entry_class} withdrawFee")
    b.gas_leg("supply", chain, ("approve", "supply"), f"approve+supply @ {project}")
    n_entry = len(b.legs)
    b.gas_leg("withdraw", chain, ("withdraw",), f"withdraw @ {project}")
    b.gas_leg("transfer", chain, ("transfer",), f"send {entry_class} back to Binance")
    entry = _sum(b.legs[:n_entry])
    exit_ = _sum(b.legs[n_entry:])
    cycle = entry + exit_ if (entry is not None and exit_ is not None) else None
    mc = (None if (not b.min_caps or any(m is None for m in b.min_caps))
          else max(b.min_caps))
    return RouteCost(entry, exit_, cycle, mc, b.stale, tuple(b.legs))
```

- [ ] **Step 4: Run — pass**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_route_costs.py -q`
Expected: ALL PASS

- [ ] **Step 5: Commit**

```bash
git add codee/services/routes/costs.py codee/tests/test_route_costs.py
git commit -m "costs-6: pure cost engine — per-leg entry/exit/cycle USD + min executable capital"
```

---

### Task 7: API — cost fields on Multi-Hop + Passive

**Files:**
- Modify: `codee/services/api/models.py`
- Modify: `codee/services/api/router.py`
- Test: `codee/tests/test_api.py`

- [ ] **Step 1: Write the failing tests** — append to `codee/tests/test_api.py`. Look at the file's existing multihop test for the established fixture pattern (it monkeypatches `BINANCE_WITHDRAW_CACHE` and seeds the DB); reuse its helpers. New tests:

```python
async def test_multihop_routes_carry_cost_fields(client_with_pools, tmp_path, monkeypatch):
    """Cost fields are additive; with caches present they are populated."""
    import json as _json
    from codee.config.config import settings
    bw = tmp_path / "bw.json"
    bw.write_text(_json.dumps({
        "withdraw": {"USDC": ["ChainA"], "ETH": ["ChainB"], "USDT": [], "BTC": []},
        "deposit": {"USDC": ["ChainA"], "ETH": ["ChainA"], "USDT": [], "BTC": []},
        "fees": {"USDC": {"ChainA": 0.5}, "ETH": {"ChainA": 0.0001, "ChainB": 0.0001}},
        "mins": {"USDC": {"ChainA": 5.0}, "ETH": {"ChainA": 0.001, "ChainB": 0.001}},
    }))
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(bw), raising=False)
    gp = tmp_path / "gas_prices.json"
    gp.write_text(_json.dumps({"fetched_at": 1, "chains": {
        "ChainA": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False},
        "ChainB": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False}},
        "class_usd": {"USDC": 1.0, "USDT": 1.0, "ETH": 2000.0, "BTC": 65000.0}}))
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(gp), raising=False)
    resp = await client_with_pools.get("/api/codee/routes/multihop?capital=USDC")
    assert resp.status_code == 200
    routes = resp.json()
    assert routes
    r = routes[0]
    for f in ("cost_entry_usd", "cost_exit_usd", "cost_cycle_usd",
              "min_capital_usd", "cost_stale", "cost_breakdown"):
        assert f in r
    multi = [x for x in routes if x["hops"] >= 2]
    if multi:
        assert multi[0]["cost_cycle_usd"] > 0
        assert any(l["kind"] == "bridge" for l in multi[0]["cost_breakdown"])
        assert multi[0]["min_capital_usd"] == pytest.approx(5.0)


async def test_multihop_cost_none_when_caches_absent(client_with_pools, tmp_path, monkeypatch):
    """No gas/fee caches at all -> costs None/stale but routes still listed (fail-open)."""
    from codee.config.config import settings
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "nope.json"), raising=False)
    resp = await client_with_pools.get("/api/codee/routes/multihop?capital=USDC")
    assert resp.status_code == 200
    routes = resp.json()
    assert routes                                  # never hidden on missing cost data
    assert routes[0]["cost_stale"] is True


async def test_passive_routes_carry_cost_fields(client_with_pools):
    resp = await client_with_pools.get("/api/codee/routes/passive")
    assert resp.status_code == 200
    assert "cost_cycle_usd" in resp.json()[0]
```

(Adapt the fixture name `client_with_pools` to the file's actual client fixture — open `codee/tests/test_api.py` and reuse whatever the existing multihop test uses, including its seeded chains. If its seeded pools use real chain names like Arbitrum, key the fee/gas fixtures on those chains instead of ChainA/ChainB and adjust the asserted min-capital value to the entry-class min ÷ 1.0.)

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_api.py -q`
Expected: new tests FAIL (missing fields)

- [ ] **Step 3: Models** — in `codee/services/api/models.py` add before `MultiHopRoute`:

```python
class CostLegModel(BaseModel):
    kind: str                              # supply | borrow | bridge | transfer | repay | withdraw
    chain: str
    detail: str
    usd: float | None
```

Add to `MultiHopRoute` AND `PassiveRoute` (identical block; `bridge_cost_usd` on MultiHopRoute stays for now — deprecated, the UI stops reading it in Task 8):

```python
    cost_entry_usd: float | None = None    # None = no cost data (fail-open) — render "—"
    cost_exit_usd: float | None = None
    cost_cycle_usd: float | None = None    # entry + mirrored exit
    min_capital_usd: float | None = None   # smallest capital Binance physically moves (withdrawMin/fraction)
    cost_stale: bool = False               # any component from last-known-good / flat fallback
    cost_breakdown: list[CostLegModel] = []
```

- [ ] **Step 4: Router** — in `codee/services/api/router.py`:

Imports: add `load_gas_config` to the config import; `CostLegModel` to the models import; and:

```python
from codee.services.routes.costs import multihop_route_cost, passive_route_cost
```

New helpers next to `_load_bridge_maps`:

```python
def _load_cost_tables() -> dict:
    """Everything costs.py needs, read fail-open from the tick caches."""
    try:
        gp = json.loads(Path(settings.GAS_PRICES_CACHE).read_text())
    except Exception:
        gp = {}
    try:
        bw = json.loads(Path(settings.BINANCE_WITHDRAW_CACHE).read_text())
    except Exception:
        bw = {}
    return {
        "units": load_gas_config()["gas_units"],
        "gas_table": gp.get("chains") or {},
        "class_usd": gp.get("class_usd") or {},
        "fees": bw.get("fees") or {},
        "mins": bw.get("mins") or {},
        "absent": not gp,            # no gas cache at all -> everything is stale
    }


def _cost_fields(rc) -> dict:
    return dict(
        cost_entry_usd=rc.entry_usd, cost_exit_usd=rc.exit_usd,
        cost_cycle_usd=rc.cycle_usd, min_capital_usd=rc.min_capital_usd,
        cost_stale=rc.stale,
        cost_breakdown=[CostLegModel(kind=l.kind, chain=l.chain, detail=l.detail, usd=l.usd)
                        for l in rc.legs],
    )
```

In `routes_multihop`, before the return add `tables = _load_cost_tables()`, and extend the comprehension:

```python
    out = []
    for p in paths:
        entry_cls = p.entry_asset_class or asset_class(p.nodes[0][2])
        rc = multihop_route_cost(
            p.nodes, p.borrow_legs, p.fractions, entry_cls,
            units=tables["units"], gas_table=tables["gas_table"],
            fees=tables["fees"], mins=tables["mins"],
            class_usd=tables["class_usd"], asset_class_fn=asset_class)
        cf = _cost_fields(rc)
        if tables["absent"]:
            cf["cost_stale"] = True
        out.append(MultiHopRoute(
            path=[MultiHopNode(chain=c, project=pr, symbol=s,
                               supply_apy=(p.supply_apys[i] if i < len(p.supply_apys) else None))
                  for i, (c, pr, s) in enumerate(p.nodes)],
            borrows=[MultiHopBorrow(symbol=bs, borrow_apr=ba) for (bs, ba) in p.borrow_legs],
            net_apy=p.net_apy, hops=p.hops, bridge_cost_usd=p.bridge_cost_usd,
            min_liquidity_usd=p.min_liquidity_usd,
            entry_asset_classes=[p.entry_asset_class] if p.entry_asset_class else [],
            incentive_conditional=any(_is_conditional(c, s, aci) for (c, _pr, s) in p.nodes),
            **cf,
        ))
    return out
```

In `routes_passive`, add `tables = _load_cost_tables()` before the loop and inside it:

```python
        cls = (_classes(r.symbol) or [None])[0]
        rc = passive_route_cost(r.chain, r.project, cls or "USDC",
                                units=tables["units"], gas_table=tables["gas_table"],
                                fees=tables["fees"], mins=tables["mins"],
                                class_usd=tables["class_usd"])
        cf = _cost_fields(rc)
        if tables["absent"]:
            cf["cost_stale"] = True
```
and `**cf,` appended to the `PassiveRoute(...)` constructor.

- [ ] **Step 5: Run API tests + full suite — pass**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_api.py codee/tests/ -q`
Expected: ALL PASS

- [ ] **Step 6: Commit**

```bash
git add codee/services/api/models.py codee/services/api/router.py codee/tests/test_api.py
git commit -m "costs-7: API ships per-route cost facts (entry/exit/cycle, min capital, breakdown, stale)"
```

---

### Task 8: VT frontend — cost column + full-width expandable viability panel

**Files (ONLY):** `F:/codefee/Volume_tracker/web/index.html` — frontend-only (deploys without restart)

All capital arithmetic stays here. VT-native dark styling (NOT the standalone amber theme).

- [ ] **Step 1: Multihop + passive view columns** — in the `VIEWS` object (~line 7857):

multihop: replace `'Bridge $'` with `'Cost $'` in `cols`, and in `row()` replace the bridge cell
`<td class="r">$${Number(d.bridge_cost_usd).toFixed(2)}</td>` with:

```js
        <td class="r">${codeeFmtCost(d)}</td>
```

passive view: append `'Cost $'` to its `cols`, add its index to `ralign`, and append `<td class="r">${codeeFmtCost(d)}</td>` to its `row()`.

Update the multihop `caveat` to:
`'Theoretical ceiling — click a route for real entry/exit execution costs and viability (per-leg liquidation risk and gated incentives ⚠ still excluded).'`

- [ ] **Step 2: Renderer + panel JS** — **scope caution:** the inline `onclick="codeeToggleCost(this)"` only works if the codee script block runs at top level (like `switchTab`). If the codee code is wrapped in an IIFE/module, attach the handler with `tr.addEventListener('click', ...)` inside `renderCodeeTable` instead of the inline attribute. In `renderCodeeTable`, replace the final row-paint line with:

```js
    codeeViewRows = rows;
    tb.innerHTML = rows.map((d, i) =>
      `<tr${d.cost_breakdown ? ` class="codee-clickable" data-ci="${i}" onclick="codeeToggleCost(this)"` : ''}>`
      + v.row(d) + '</tr>').join('');
```

Add near the other codee helpers:

```js
  let codeeViewRows = [];

  function codeeFmtCost(d) {
    if (d.cost_cycle_usd == null) return '—';
    return '$' + Number(d.cost_cycle_usd).toFixed(2) + (d.cost_stale ? ' <span title="cost data stale/cached">⚠</span>' : '');
  }

  function codeeToggleCost(tr) {
    const d = codeeViewRows[Number(tr.dataset.ci)];
    if (!d) return;
    const wasOpen = tr.nextElementSibling && tr.nextElementSibling.classList.contains('codee-cost-row');
    document.querySelectorAll('.codee-cost-row').forEach((r) => r.remove());   // one open at a time
    if (wasOpen) return;
    const row = document.createElement('tr');
    row.className = 'codee-cost-row';
    row.innerHTML = `<td colspan="${tr.children.length}">${codeeCostPanel(d)}</td>`;
    tr.after(row);
    const inp = row.querySelector('.codee-cap-input');
    inp.addEventListener('input', () => codeeRecalcViability(row, d));
    inp.addEventListener('click', (e) => e.stopPropagation());
    codeeRecalcViability(row, d);
  }

  function codeeCostPanel(d) {
    const legs = (d.cost_breakdown || []).map((l) =>
      `<tr><td class="ck">${l.kind}</td><td>${l.chain}</td><td>${l.detail}</td>
       <td class="r">${l.usd == null ? '—' : '$' + l.usd.toFixed(4)}</td></tr>`).join('');
    const f = (v) => v == null ? '—' : '$' + v.toFixed(2);
    const prefill = d.min_capital_usd != null ? Math.ceil(d.min_capital_usd) : 1000;
    return `<div class="codee-cost-panel">
      <div class="ccp-block">
        <div class="ccp-title">EXECUTION COST${d.cost_stale ? ' <span class="ccp-stale">⚠ stale data</span>' : ''}</div>
        <table class="ccp-legs"><tbody>${legs}</tbody></table>
        <div class="ccp-totals">
          <span>ENTRY ${f(d.cost_entry_usd)}</span><span>EXIT ${f(d.cost_exit_usd)}</span>
          <span class="ccp-cycle">FULL CYCLE ${f(d.cost_cycle_usd)}</span>
        </div>
      </div>
      <div class="ccp-block">
        <div class="ccp-title">VIABILITY</div>
        <div class="ccp-kv"><span>Min capital (executable)</span><b>${f(d.min_capital_usd)}</b></div>
        <div class="ccp-kv"><span>Capital</span>
          <span>$ <input class="codee-cap-input" type="number" min="1" value="${prefill}"></span></div>
        <div class="ccp-kv"><span>Payback</span><b class="codee-pb">—</b></div>
        <div class="ccp-kv"><span>APY drag</span><b class="codee-drag">—</b></div>
        <div class="ccp-kv"><span>Net APY after costs</span><b class="codee-net">—</b></div>
      </div>
    </div>`;
  }

  function codeeRecalcViability(row, d) {
    const cost = d.cost_cycle_usd;
    const spread = d.net_apy ?? d.effective_apy ?? d.spread;   // multihop / passive / generic
    const cap = Number(row.querySelector('.codee-cap-input').value);
    const set = (sel, txt, warn) => {
      const el = row.querySelector(sel);
      el.textContent = txt;
      el.classList.toggle('ccp-warn', !!warn);
    };
    if (cost == null || !cap || cap <= 0 || spread == null || spread <= 0) {
      set('.codee-pb', '—'); set('.codee-drag', '—'); set('.codee-net', '—');
      return;
    }
    const pbDays = cost * 365 / (cap * spread / 100);
    const dragPct = cost / cap * 100;                          // one cycle amortized over 1y
    set('.codee-pb', pbDays > 365 ? '>1 year' : pbDays.toFixed(1) + ' days', pbDays > 30);
    set('.codee-drag', '−' + dragPct.toFixed(2) + '%', dragPct >= spread);
    set('.codee-net', (spread - dragPct).toFixed(2) + '%', spread - dragPct <= 0);
  }
```

- [ ] **Step 3: CSS** — add to the codee styles block (VT palette: `#02C076` green, `#F6465D` red, `#F0B90B` amber, `var(--text-3)`-style muted grays already used by the codee tab):

```css
  .codee-clickable { cursor: pointer; }
  .codee-cost-row > td { padding: 0 !important; background: rgba(132,142,156,0.04); }
  .codee-cost-panel { display: flex; gap: 32px; padding: 16px 20px; width: 100%; }
  .codee-cost-panel .ccp-block { flex: 1; min-width: 0; }
  .ccp-title { font-size: 11px; letter-spacing: .08em; color: #848e9c; margin-bottom: 8px; }
  .ccp-stale { color: #F0B90B; }
  .ccp-legs { width: 100%; font-size: 12px; }
  .ccp-legs td { padding: 2px 8px 2px 0; color: #c9d1d9; }
  .ccp-legs .ck { color: #848e9c; text-transform: uppercase; font-size: 10px; }
  .ccp-totals { display: flex; gap: 24px; margin-top: 10px; font-size: 12px; color: #848e9c; }
  .ccp-totals .ccp-cycle { color: #c9d1d9; font-weight: 600; }
  .ccp-kv { display: flex; justify-content: space-between; padding: 4px 0; font-size: 13px; }
  .ccp-kv b { font-variant-numeric: tabular-nums; }
  .codee-cap-input { width: 110px; background: transparent; border: 1px solid rgba(132,142,156,0.35);
    border-radius: 4px; color: inherit; padding: 2px 6px; font: inherit; }
  .ccp-warn { color: #F6465D; }
```

- [ ] **Step 4: Manual verification** — run the VT server locally (or point at the prod API): open the Codee tab → Multi-Hop. Verify: Cost $ column renders ('—' until the first post-deploy tick populates the caches); clicking a route opens ONE full-width panel; capital prefilled with min capital; typing 5000 instantly updates payback/drag/net; clicking again closes; passive rows behave the same.

- [ ] **Step 5: Commit**

```bash
git add web/index.html
git commit -m "costs-8: expandable per-route cost panel — breakdown, editable capital, dynamic payback/drag/net"
```

---

### Task 9: Mirror backend to AAVE_STRAT + full suites

**Files:** every file from Tasks 1–7 mirrored into `F:/codefee/AAVE_STRAT` at the same path WITHOUT the `codee/` prefix, with imports rewritten `codee.config...` → `config...` etc. The standalone `web/index.html` has no Multi-Hop tab — frontend is NOT mirrored (same as T4 v1.1/v1.2 mirrors).

- [ ] **Step 1:** Copy/adapt: `config/gas.json`, `config/config.py`, `config/chains.json`, `sources/binance/withdraw.py`, `sources/gas/` (new), `services/pools/ingestor.py`, `services/routes/analyzer.py`, `services/routes/costs.py` (new), `services/api/models.py`, `services/api/router.py`, and tests `test_config.py`, `test_binance_withdraw.py`, `test_gas_client.py` (new), `test_pools_ingestor.py`, `test_analyzer_multihop.py`, `test_route_costs.py` (new), `test_api.py`. Strip the `codee.` import prefix in every mirrored file.

- [ ] **Step 2: Run the full AAVE_STRAT suite**

Run: `cd F:/codefee/AAVE_STRAT && .venv/Scripts/pytest -q`
Expected: ALL PASS

- [ ] **Step 3: Commit (mirror)**

```bash
git add config/ sources/ services/ tests/
git commit -m "Route costs (mirror): per-leg execution cost engine + min-capital/viability API fields"
```

- [ ] **Step 4: Run the full VT suite one last time**

Run: `cd F:/codefee/Volume_tracker && PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/ -q`
Expected: ALL PASS

---

### Task 10: Deploy to prod

Backend + ingestor changed → service RESTART required (not frontend-only). Follow `F:/codefee/Volume_tracker/DEPLOY.md` (git-bundle flow; server 199.247.3.163, credentials in VT CLAUDE.md — ask Alexandre if absent).

- [ ] **Step 1:** Bundle and ship per DEPLOY.md; restart the service.
- [ ] **Step 2: Verify live:** `GET /api/codee/routes/multihop?limit=5` returns `cost_cycle_usd != null` after the first tick (≤60 min; before that `cost_stale: true` / `—` is expected and correct). Check the dashboard panel renders with real numbers; spot-check one route's bridge fee against Binance's withdrawal page.
- [ ] **Step 3:** Update `docs/codee-backlog.md` in both repos: route-costs DONE + deployed (date, server HEAD).
