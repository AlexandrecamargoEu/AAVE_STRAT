# DEX Pool Fee Coverage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fill the DEX radar `FEE` column for constant-fee AMMs (doc-sourced static map) and contract-readable fees (CL/Algebra/Curve read on-chain per cycle), with dynamic fees flagged for the UI.

**Architecture:** Two complementary paths. Part A extends the read-side static map (`default_fee_by_project`) for single-fee AMMs. Part B adds a new `sources/onchain/` module that reads each contract-readable pool's current fee with one `eth_call` per pool (bounded concurrency, fail-open), resolves missing pool addresses by harvesting them from the GeckoTerminal crawl we already run, stores the result in `fee_pct`, and a new `fee_is_dynamic` API flag is derived on read for Algebra pools.

**Tech Stack:** Python 3.13, asyncio, aiohttp, SQLite (aiosqlite), FastAPI, Pydantic v2, pytest. Windows (`.venv\Scripts\`). No web3/eth ABI library — hex encode/decode is hand-rolled for the trivial no-arg getters only.

## Global Constraints

- HTTP-only, read-only: on-chain access is `eth_call` via public JSON-RPC (no signing, no wallet, no gas). Mirror `sources/gas/client.py`.
- Never fabricate a fee. A pool with no resolvable source stays `None` → renders `—`.
- Fail-open everywhere: any failure (RPC, decode, address) leaves the prior snapshot value untouched (last-known-good) and never breaks the lending tick.
- All tests offline against captured fixtures (`tests/fixtures/`). TDD: test first.
- Config loaders live in `config/config.py`, read JSON from `config/`, `@lru_cache(maxsize=1)`.
- `normalize_symbol(sym)` uppercases + folds glyphs; use it for all symbol matching.
- Store raw, compute-on-read where possible: `fee_is_dynamic` and the static-map fallback are derived in `router.py`, not stored.

---

### Task 1: Config — on-chain fee ABI map

**Files:**
- Create: `config/dex_fee_abi.json`
- Modify: `config/config.py` (add `load_dex_fee_abi`)
- Test: `tests/test_config_dex_fee_abi.py`

**Interfaces:**
- Produces: `load_dex_fee_abi() -> dict` with keys `families` (`{name: {selector, ret, denom, fee_word?}}`), `family_by_project` (`{project: family}`), `dynamic_families` (`[str]`).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_config_dex_fee_abi.py
from config.config import load_dex_fee_abi


def test_dex_fee_abi_shape():
    cfg = load_dex_fee_abi()
    assert set(cfg) >= {"families", "family_by_project", "dynamic_families"}
    # univ3 fee() getter is the canonical, well-known selector
    assert cfg["families"]["univ3"]["selector"] == "0xddca3f43"
    assert cfg["families"]["univ3"]["denom"] == 10000
    # camelot is Algebra and Algebra is a dynamic-fee family
    assert cfg["family_by_project"]["camelot-v3"] == "algebra"
    assert "algebra" in cfg["dynamic_families"]
    # every project maps to a defined family
    for fam in cfg["family_by_project"].values():
        assert fam in cfg["families"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\pytest tests/test_config_dex_fee_abi.py -v`
Expected: FAIL — `load_dex_fee_abi` does not exist.

- [ ] **Step 3: Create the config file**

```json
{
  "families": {
    "univ3":   { "method": "fee()",         "selector": "0xddca3f43", "ret": "uint",  "denom": 10000 },
    "algebra": { "method": "globalState()", "selector": "0xe76c01e4", "ret": "tuple", "fee_word": 2, "denom": 10000 },
    "curve":   { "method": "fee()",         "selector": "0xddca3f43", "ret": "uint",  "denom": 100000000 }
  },
  "family_by_project": {
    "uniswap-v3": "univ3", "uniswap-v4": "univ3", "sushiswap-v3": "univ3",
    "pancakeswap-amm-v3": "univ3", "alien-base-v3": "univ3",
    "sparkdex-v3.1": "univ3", "sparkdex-v4": "univ3", "hyperswap-v3": "univ3",
    "camelot-v3": "algebra", "pharaoh-v3": "algebra", "ramses-hl": "algebra",
    "shadow-exchange-clmm": "algebra", "blackhole-clmm": "algebra",
    "curve-dex": "curve"
  },
  "dynamic_families": ["algebra"]
}
```

> NOTE: `algebra.selector` (`0xe76c01e4`), `algebra.fee_word` (2), and every
> `denom` are **provisional** — Task 6 pins them against a captured real
> `eth_call`. If the captured camelot fee doesn't match camelot's UI, fix these
> values there. `univ3` `fee()` `0xddca3f43` is the well-known canonical value.

- [ ] **Step 4: Add the loader**

In `config/config.py`, after `load_dex_types` (around line 100):

```python
@lru_cache(maxsize=1)
def load_dex_fee_abi() -> dict:
    return _load_json("dex_fee_abi.json")
```

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv\Scripts\pytest tests/test_config_dex_fee_abi.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add config/dex_fee_abi.json config/config.py tests/test_config_dex_fee_abi.py
git commit -m "feat: dex fee ABI config + loader"
```

---

### Task 2: Pure decode — `sources/onchain/parse.py`

**Files:**
- Create: `sources/onchain/__init__.py` (empty)
- Create: `sources/onchain/parse.py`
- Test: `tests/test_onchain_parse.py`

**Interfaces:**
- Consumes: a `families` entry dict from Task 1 (`{selector, ret, denom, fee_word?}`).
- Produces:
  - `fee_calldata(fam: dict) -> str` — returns `fam["selector"]` (the eth_call `data`; no args).
  - `decode_fee(fam: dict, return_hex: str) -> float | None` — slices the ABI return, applies `denom`, returns percent or `None`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_onchain_parse.py
from sources.onchain.parse import fee_calldata, decode_fee

UNIV3 = {"selector": "0xddca3f43", "ret": "uint", "denom": 10000}
ALGEBRA = {"selector": "0xe76c01e4", "ret": "tuple", "fee_word": 2, "denom": 10000}


def _word(n):  # a 32-byte ABI word as 64 hex chars
    return f"{n:064x}"


def test_calldata_is_selector():
    assert fee_calldata(UNIV3) == "0xddca3f43"


def test_decode_uint_fee_tier():
    # uniswap-v3 0.05% tier -> raw 500 -> 500/10000 = 0.05
    assert decode_fee(UNIV3, "0x" + _word(500)) == 0.05
    # 0.3% tier -> raw 3000
    assert decode_fee(UNIV3, "0x" + _word(3000)) == 0.3


def test_decode_tuple_picks_fee_word():
    # globalState() returns 7 words; fee is word index 2. Set word2 = 100 -> 0.01%
    words = [_word(99), _word(1), _word(100)] + [_word(0)] * 4
    assert decode_fee(ALGEBRA, "0x" + "".join(words)) == 0.01


def test_decode_empty_or_revert_is_none():
    assert decode_fee(UNIV3, "0x") is None
    assert decode_fee(UNIV3, "") is None
    assert decode_fee(UNIV3, None) is None
    # too short for the requested word -> None, never a crash
    assert decode_fee(ALGEBRA, "0x" + _word(1)) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\pytest tests/test_onchain_parse.py -v`
Expected: FAIL — module `sources.onchain.parse` does not exist.

- [ ] **Step 3: Implement the pure functions**

```python
# sources/onchain/parse.py
"""Pure decode of eth_call returns for pool fee getters. NO I/O.

Only the trivial no-arg getters (fee(), globalState()) are handled — the call
data is just the 4-byte selector, the return is 32-byte ABI words. fee() returns
one uint; globalState() returns a tuple whose `fee_word`-th word holds the fee.
Raw fee -> percent via the per-family `denom`. Anything malformed -> None."""


def fee_calldata(fam: dict) -> str:
    """The eth_call `data` for this family's getter (selector only, no args)."""
    return fam["selector"]


def _word(return_hex: str, index: int) -> int | None:
    h = (return_hex or "").removeprefix("0x")
    start, end = index * 64, index * 64 + 64
    if len(h) < end:
        return None
    try:
        return int(h[start:end], 16)
    except ValueError:
        return None


def decode_fee(fam: dict, return_hex: str | None) -> float | None:
    """Percent fee from an eth_call return, or None if empty/malformed."""
    idx = fam.get("fee_word", 0) if fam.get("ret") == "tuple" else 0
    raw = _word(return_hex, idx)
    if raw is None:
        return None
    return raw / fam["denom"]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv\Scripts\pytest tests/test_onchain_parse.py -v`
Expected: PASS (all 4 tests)

- [ ] **Step 5: Commit**

```bash
git add sources/onchain/__init__.py sources/onchain/parse.py tests/test_onchain_parse.py
git commit -m "feat: pure eth_call fee decode (univ3 + algebra)"
```

---

### Task 3: On-chain client — `sources/onchain/client.py`

**Files:**
- Create: `sources/onchain/client.py`
- Test: `tests/test_onchain_client.py`

**Interfaces:**
- Consumes: `fee_calldata`/`decode_fee` (Task 2); RPC url lists shaped like `gas.json` `rpcs` (`{chain: [url, ...]}`).
- Produces: `OnchainClient` async-context-manager with
  `async def fetch_fees(self, rpcs: dict[str, list[str]], calls: list[dict]) -> dict[str, float]`
  where each call is `{"pool_id": str, "chain": str, "address": str, "fam": dict}`
  and the result is `{pool_id: fee_pct}` (only successful reads present).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_onchain_client.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\pytest tests/test_onchain_client.py -v`
Expected: FAIL — module `sources.onchain.client` does not exist.

- [ ] **Step 3: Implement the client**

```python
# sources/onchain/client.py
"""Per-pool fee via public JSON-RPC eth_call. HTTP-only, read-only (no signing).

One eth_call per pool, bounded concurrency, fail-open: a reverted/empty call or a
chain with no configured RPC is omitted from the result (caller keeps the prior
value). Mirrors sources/gas/client.py."""
import asyncio
import logging

import aiohttp

from sources.onchain.parse import fee_calldata, decode_fee

DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=20)
MAX_CONCURRENCY = 20

log = logging.getLogger("codee.onchain")


class OnchainClient:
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

    async def _eth_call(self, url: str, to: str, data: str) -> str:
        assert self._session is not None, "use as async context manager"
        body = {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                "params": [{"to": to, "data": data}, "latest"]}
        async with self._session.post(url, json=body) as resp:
            resp.raise_for_status()
            out = await resp.json(content_type=None)
        if "error" in out:
            raise RuntimeError(out["error"])
        return out["result"]

    async def _one(self, sem, urls, call):
        async with sem:
            data = fee_calldata(call["fam"])
            for url in urls:
                try:
                    ret = await self._eth_call(url, call["address"], data)
                    fee = decode_fee(call["fam"], ret)
                    if fee is not None:
                        return call["pool_id"], fee
                    return None
                except Exception as e:
                    log.warning("[onchain] %s via %s failed (%s)",
                                call["pool_id"], url, e)
            return None

    async def fetch_fees(self, rpcs: dict[str, list[str]],
                         calls: list[dict]) -> dict[str, float]:
        sem = asyncio.Semaphore(MAX_CONCURRENCY)
        tasks = [self._one(sem, rpcs[c["chain"]], c)
                 for c in calls if c["chain"] in rpcs]
        results = await asyncio.gather(*tasks)
        return {pid: fee for r in results if r for (pid, fee) in [r]}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv\Scripts\pytest tests/test_onchain_client.py -v`
Expected: PASS (both tests)

- [ ] **Step 5: Commit**

```bash
git add sources/onchain/client.py tests/test_onchain_client.py
git commit -m "feat: OnchainClient.fetch_fees (per-pool eth_call, fail-open)"
```

---

### Task 4: Address harvest in the GT crawl

**Files:**
- Modify: `services/pools/ingestor.py` — `_refresh_gt_pools` (around lines 270–361)
- Modify: `config/config.py` (add `GT_POOL_ADDRS_CACHE` setting if not present — see below)
- Test: `tests/test_gt_addr_harvest.py`

**Interfaces:**
- Produces: pure helper `harvest_gt_addresses(parsed_pools: list[dict]) -> dict[str, list]`
  in `sources/geckoterminal/parse.py`, keyed `"{chain}|{NORMSYM}|{project}"` →
  `[address, tvl]`, highest-TVL kept on collision. (`parse_gt_pool` already
  returns `pool_id` = `gt:net:addr`, `chain`, `project`, `symbol`, `tvl_usd`.)
- The crawl persists the harvested map to `data/gt_pool_addrs.json` (gitignored).

- [ ] **Step 1: Write the failing test (pure harvest helper)**

```python
# tests/test_gt_addr_harvest.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\pytest tests/test_gt_addr_harvest.py -v`
Expected: FAIL — `harvest_gt_addresses` not defined.

- [ ] **Step 3: Implement the pure helper**

In `sources/geckoterminal/parse.py`, add at the end:

```python
from config.config import normalize_symbol


def harvest_gt_addresses(parsed_pools: list[dict]) -> dict[str, list]:
    """Map '{chain}|{NORMSYM}|{project}' -> [address, tvl] from parsed GT pools,
    keeping the highest-TVL address per key. Used to resolve a pool contract
    address for llama-sourced rows (DefiLlama gives only a UUID). pool_id is
    'gt:network:address'."""
    out: dict[str, list] = {}
    for p in parsed_pools:
        addr = (p.get("pool_id") or "").split(":", 2)[-1]
        if not addr:
            continue
        key = f"{p['chain']}|{normalize_symbol(p['symbol'])}|{p['project']}"
        tvl = p.get("tvl_usd") or 0.0
        if key not in out or tvl > out[key][1]:
            out[key] = [addr, tvl]
    return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv\Scripts\pytest tests/test_gt_addr_harvest.py -v`
Expected: PASS

- [ ] **Step 5: Wire the harvest into the crawl + persist**

In `services/pools/ingestor.py`, inside `_refresh_gt_pools`, the per-pool loop
(around line 315) currently `continue`s for `family_covered` and excluded pools
*before* a row is built. Collect **every** parsed pool for harvesting regardless
of those skips. Add near the top of the method (after `rows = []`, ~line 286):

```python
        harvested: list[dict] = []
```

Immediately after `p = parse_gt_pool(raw, net_id, chain)` and the `if p is None: continue` (line ~317), add:

```python
                        harvested.append(p)
```

Then after the crawl writes its snapshot (after the `executemany` INSERT at
~line 361, still inside the method), persist the harvested map:

```python
        from sources.geckoterminal.parse import harvest_gt_addresses
        try:
            ap = Path(settings.GT_POOL_ADDRS_CACHE)
            ap.parent.mkdir(parents=True, exist_ok=True)
            ap.write_text(json.dumps(harvest_gt_addresses(harvested)))
        except Exception:
            log.exception("[GT] address harvest persist failed (non-fatal)")
```

Add the setting in `config/config.py` `Settings` (alongside the other
`*_CACHE` paths):

```python
    GT_POOL_ADDRS_CACHE: str = "data/gt_pool_addrs.json"
```

- [ ] **Step 6: Run the GT ingestor test suite to confirm no regression**

Run: `.venv\Scripts\pytest tests/test_pools_ingestor.py tests/test_geckoterminal.py -v`
Expected: PASS (existing tests unaffected; harvest is additive)

- [ ] **Step 7: Commit**

```bash
git add sources/geckoterminal/parse.py services/pools/ingestor.py config/config.py tests/test_gt_addr_harvest.py
git commit -m "feat: harvest GT pool addresses during crawl for llama-row resolution"
```

---

### Task 5: Address resolution + `_enrich_dex_fees` orchestration

**Files:**
- Modify: `services/pools/ingestor.py` — add `_enrich_dex_fees`, call in `run_once`
- Create: `services/dex/fee_addr.py` (pure address resolver)
- Test: `tests/test_fee_addr.py`

**Interfaces:**
- Consumes: `OnchainClient.fetch_fees` (Task 3), `load_dex_fee_abi` (Task 1),
  `harvest_gt_addresses` output (Task 4), `load_gas_config()["rpcs"]`.
- Produces: pure `resolve_pool_address(pool_id, chain, project, symbol, addr_map) -> str | None`
  in `services/dex/fee_addr.py`.

- [ ] **Step 1: Write the failing test (pure resolver)**

```python
# tests/test_fee_addr.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\pytest tests/test_fee_addr.py -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement the resolver**

```python
# services/dex/fee_addr.py
"""Resolve a pool's contract address for on-chain fee reads. NO I/O.

GT-sourced rows carry the address in the pool_id ('gt:network:address').
llama-sourced rows (DefiLlama UUID, no address) are matched against the
GT-crawl harvest map keyed '{chain}|{NORMSYM}|{project}'."""
from config.config import normalize_symbol


def resolve_pool_address(pool_id: str, chain: str, project: str,
                         symbol: str, addr_map: dict) -> str | None:
    if pool_id.startswith("gt:"):
        addr = pool_id.split(":", 2)[-1]
        return addr or None
    hit = addr_map.get(f"{chain}|{normalize_symbol(symbol)}|{project}")
    return hit[0] if hit else None
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv\Scripts\pytest tests/test_fee_addr.py -v`
Expected: PASS

- [ ] **Step 5: Add `_enrich_dex_fees` to the ingestor**

In `services/pools/ingestor.py`, add imports near the top with the other source
imports:

```python
from sources.onchain.client import OnchainClient
from services.dex.fee_addr import resolve_pool_address
from config.config import load_dex_fee_abi
```

Add the method (place it after `_refresh_dex_snapshot`):

```python
    async def _enrich_dex_fees(self, ts: int) -> None:
        """Read the CURRENT on-chain fee for contract-readable DEX pools
        (CL/Algebra/Curve per dex_fee_abi) and store it in fee_pct. Address comes
        from the pool_id (GT rows) or the GT-crawl harvest map (llama rows).
        Fail-open: unresolved/failed pools keep their prior fee."""
        abi = load_dex_fee_abi()
        fam_by_proj = abi["family_by_project"]
        rpcs = load_gas_config()["rpcs"]
        try:
            addr_map = json.loads(Path(settings.GT_POOL_ADDRS_CACHE).read_text())
        except Exception:
            addr_map = {}
        rows = await self.db.fetch_all(
            "SELECT pool_id, chain, project, symbol FROM dex_pools_snapshot")
        calls = []
        for pool_id, chain, project, symbol in rows:
            fam_name = fam_by_proj.get(project)
            if not fam_name:
                continue
            addr = resolve_pool_address(pool_id, chain, project, symbol, addr_map)
            if not addr:
                continue
            calls.append({"pool_id": pool_id, "chain": chain, "address": addr,
                          "fam": abi["families"][fam_name]})
        if not calls:
            return
        client = self._onchain or OnchainClient()
        async with client:
            fees = await client.fetch_fees(rpcs, calls)
        for pool_id, fee in fees.items():
            await self.db.execute(
                "UPDATE dex_pools_snapshot SET fee_pct=? WHERE pool_id=?",
                (fee, pool_id))
        log.info("[Ingestor] on-chain fee enrich: %d/%d pools updated",
                 len(fees), len(calls))
```

Make the client injectable for tests. In `__init__` (line 66), add an
`onchain=None` parameter to the signature and `self._onchain = onchain` to the
body (alongside `self._gt = gt` at line 73):

```python
    def __init__(self, db: SqliteClient, defillama=None, merkl=None, binance=None,
                 aci=None, gas=None, gt=None, onchain=None):
        ...
        self._gt = gt
        self._onchain = onchain
```

- [ ] **Step 6: Call it in `run_once`**

In `run_once`, immediately after the `_refresh_gt_pools` try/except block
(after line ~183), add:

```python
        # On-chain fee enrichment for contract-readable pools (CL/Algebra/Curve).
        # Runs AFTER the GT crawl so the address-harvest cache exists. Fail-open.
        try:
            await self._enrich_dex_fees(ts)
        except Exception:
            log.exception("[Ingestor] on-chain fee enrich failed (non-fatal)")
```

- [ ] **Step 7: Run the full ingestor suite**

Run: `.venv\Scripts\pytest tests/test_pools_ingestor.py -v`
Expected: PASS (the new step is guarded; with no fake injected the suite paths that don't exercise DEX are unaffected — if a test runs `run_once` end to end, `_enrich_dex_fees` finds no `family_by_project` rows or no RPC and no-ops).

- [ ] **Step 8: Commit**

```bash
git add services/dex/fee_addr.py services/pools/ingestor.py tests/test_fee_addr.py
git commit -m "feat: on-chain DEX fee enrichment step (resolve address + store fee_pct)"
```

---

### Task 6: Pin Algebra selector/denominator against a real call

**Files:**
- Create: `scripts/poc_onchain_fee.py` (throwaway verification helper)
- Modify: `config/dex_fee_abi.json` (only if the capture disproves the provisional values)
- Modify: `tests/test_onchain_parse.py` (add a fixture-backed real-return assertion)
- Create: `tests/fixtures/onchain_fee_returns.json`

**Interfaces:**
- Consumes: `OnchainClient` (Task 3), `load_dex_fee_abi` (Task 1).

> This task needs network + a known pool address. Use the GT crawl or a block
> explorer to get one live camelot-v3 pool address on Arbitrum and one
> uniswap-v3 pool address with a known tier. **Requires the user's OK for a
> public-RPC call** (read-only, no key).

- [ ] **Step 1: Write the capture helper**

```python
# scripts/poc_onchain_fee.py
"""One-off: capture a real eth_call fee return for one univ3 and one algebra pool,
print the decoded percent, and dump the raw returns to a fixture. Verify the
algebra value against camelot's UI before trusting the config."""
import asyncio, json
from pathlib import Path
from sources.onchain.client import OnchainClient
from sources.onchain.parse import decode_fee
from config.config import load_dex_fee_abi, load_gas_config

# FILL with one real pool each (address + chain) before running:
POOLS = [
    {"label": "univ3", "chain": "Arbitrum", "address": "0x...", "fam": "univ3"},
    {"label": "algebra-camelot", "chain": "Arbitrum", "address": "0x...", "fam": "algebra"},
]


async def main():
    abi = load_dex_fee_abi(); rpcs = load_gas_config()["rpcs"]
    fixture = {}
    async with OnchainClient() as c:
        for p in POOLS:
            fam = abi["families"][p["fam"]]
            url = rpcs[p["chain"]][0]
            ret = await c._eth_call(url, p["address"], fam["selector"])
            print(p["label"], "raw:", ret, "-> fee%:", decode_fee(fam, ret))
            fixture[p["fam"]] = ret
    Path("tests/fixtures/onchain_fee_returns.json").write_text(json.dumps(fixture, indent=2))


asyncio.run(main())
```

- [ ] **Step 2: Run it and verify against the UI**

Run: `.venv\Scripts\python scripts\poc_onchain_fee.py`
Expected: prints a sane percent for each (e.g. univ3 `0.05`/`0.3`; camelot a small
value like `0.01`–`1.0`). **Cross-check the camelot number against camelot's app
/ GeckoTerminal.** If the algebra value is wrong, adjust `selector`, `fee_word`,
or `denom` in `config/dex_fee_abi.json` and re-run until it matches.

- [ ] **Step 3: Add a fixture-backed regression test**

```python
# append to tests/test_onchain_parse.py
import json
from pathlib import Path
from config.config import load_dex_fee_abi


def test_real_returns_decode_to_expected():
    fx = json.loads(Path("tests/fixtures/onchain_fee_returns.json").read_text())
    abi = load_dex_fee_abi()["families"]
    # univ3 capture decodes to a standard tier
    assert decode_fee(abi["univ3"], fx["univ3"]) in (0.01, 0.05, 0.3, 1.0)
    # algebra capture decodes to a plausible live fee (0 < f <= 10%)
    f = decode_fee(abi["algebra"], fx["algebra"])
    assert f is not None and 0 < f <= 10
```

- [ ] **Step 4: Run the test**

Run: `.venv\Scripts\pytest tests/test_onchain_parse.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add scripts/poc_onchain_fee.py tests/fixtures/onchain_fee_returns.json tests/test_onchain_parse.py config/dex_fee_abi.json
git commit -m "test: pin on-chain fee selectors/denominators against real eth_call captures"
```

---

### Task 7: API — `fee_is_dynamic` flag

**Files:**
- Modify: `services/api/models.py` — `DexPool` (around line 163)
- Modify: `services/api/router.py` — `dex_pools` (around lines 385–398)
- Test: `tests/test_api.py` (add a case)

**Interfaces:**
- Consumes: `load_dex_fee_abi()["dynamic_families"]` and `family_by_project` (Task 1).
- Produces: `DexPool.fee_is_dynamic: bool`.

- [ ] **Step 1: Write the failing test**

```python
# add to tests/test_api.py (follow the existing dex_pools test setup)
@pytest.mark.asyncio
async def test_dex_pool_fee_is_dynamic_flag(api_client_with_dex):
    # fixture inserts a camelot-v3 row (algebra) and a uniswap-v2 row (amm)
    rows = await api_client_with_dex.get("/api/codee/dex/pools")
    data = {r["project"]: r for r in rows.json()}
    assert data["camelot-v3"]["fee_is_dynamic"] is True
    assert data["uniswap-v2"]["fee_is_dynamic"] is False
```

> If `tests/test_api.py` has no DEX-pool fixture yet, add a minimal one that
> inserts two `dex_pools_snapshot` rows (camelot-v3 + uniswap-v2) following the
> existing in-memory-DB pattern used by the other api tests in that file.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\pytest tests/test_api.py::test_dex_pool_fee_is_dynamic_flag -v`
Expected: FAIL — `fee_is_dynamic` not in payload.

- [ ] **Step 3: Add the model field**

In `services/api/models.py`, in `DexPool` after `fee_is_default` (line ~171):

```python
    fee_is_dynamic: bool = False  # adaptive/per-block fee (Algebra); value is a per-cycle snapshot
```

- [ ] **Step 4: Set it on read**

In `services/api/router.py` `dex_pools`, after `default_fee = ...` (line ~391),
add:

```python
    dyn_families = set(dexfee.get("dynamic_families") or [])
    fam_by_proj = dexfee.get("family_by_project") or {}
```

where `dexfee` is loaded next to `dexcfg`:

```python
    try:
        dexfee = load_dex_fee_abi()
    except Exception:
        dexfee = {}
```

(add `from config.config import load_dex_fee_abi` to the router imports).

Then in the `DexPool(...)` construction add the kwarg:

```python
                    fee_is_dynamic=(fam_by_proj.get(r[2]) in dyn_families),
```

(`r[2]` is `project`, matching the existing SELECT column order.)

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv\Scripts\pytest tests/test_api.py::test_dex_pool_fee_is_dynamic_flag -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add services/api/models.py services/api/router.py tests/test_api.py
git commit -m "feat: DexPool.fee_is_dynamic flag (derived from dex_fee_abi)"
```

---

### Task 8: Part A — extend the constant-fee static map

**Files:**
- Modify: `config/dex_types.json` — `default_fee_by_project`
- Test: `tests/test_dex_classify.py` (extend the existing `default_fee_by_project` test at line ~195)

**Interfaces:**
- Consumes: nothing new; uses the existing read-side application in `router.py`.

> **Scoping (needs prod access):** before editing, pull the real list of
> single-fee AMM projects that appear with an empty fee:
> `SELECT DISTINCT project FROM dex_pools_snapshot WHERE fee_pct IS NULL` from
> the production DB (paramiko, per the established deploy/verify scripts —
> **requires the user's one-time SSH approval**). Add an entry ONLY for
> protocols with a single protocol-wide swap fee (exclude ve(3,3)/solidly,
> StableSwap, and CL-tier — those are on-chain or stay `—`). Each value is the
> documented constant from that protocol's docs.

- [ ] **Step 1: Write the failing test**

```python
# extend tests/test_dex_classify.py
def test_default_fee_map_covers_known_single_fee_amms():
    f = load_dex_types()["default_fee_by_project"]
    # documented protocol constants (verify each against the protocol's docs)
    assert f["uniswap-v2"] == 0.3
    assert f["pancakeswap-amm"] == 0.25
    assert f["sushiswap"] == 0.3
    # newly added single-fee forks present in the live feed
    assert f["raydium-amm"] == 0.25
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\pytest tests/test_dex_classify.py -k default_fee -v`
Expected: FAIL — `raydium-amm` (and other new keys) absent.

- [ ] **Step 3: Extend the map**

In `config/dex_types.json` `default_fee_by_project`, add the doc-sourced
constants for the single-fee projects found in the prod scoping query. Example
(replace/extend with the actual feed list + verified doc values):

```json
  "default_fee_by_project": {
    "uniswap-v2": 0.3, "sushiswap": 0.3, "pancakeswap-amm": 0.25,
    "quickswap-dex": 0.3, "pangolin-v2": 0.3, "mdex": 0.3,
    "raydium-amm": 0.25
  },
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv\Scripts\pytest tests/test_dex_classify.py -k default_fee -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add config/dex_types.json tests/test_dex_classify.py
git commit -m "feat: extend constant-fee AMM static map (doc-sourced)"
```

---

### Task 9: Full suite + golden regression

**Files:**
- Possibly modify: `tests/fixtures/golden_payload_20260525.json` (only if the DexPool shape change is locked there)

- [ ] **Step 1: Run the whole offline suite**

Run: `.venv\Scripts\pytest`
Expected: PASS. If `test_golden` fails, diff the payload: the only intended
change is the additive `fee_is_dynamic` field (and possibly more populated
`fee_pct` values). Confirm the diff is exactly that, then update the locked
fixture.

- [ ] **Step 2: Update the golden fixture if (and only if) the diff is the intended additive change**

```bash
# inspect the diff first; update only after confirming it's fee_is_dynamic / fee_pct
git add tests/fixtures/golden_payload_20260525.json
git commit -m "test: relock golden payload for fee_is_dynamic field"
```

- [ ] **Step 3: Final commit if anything else pending**

```bash
git status
```

---

## Self-Review

**Spec coverage:**
- Part A (static map) → Task 8. ✓
- Part B module (`sources/onchain/` client+parse) → Tasks 2, 3. ✓
- Per-family ABI config → Task 1. ✓
- Address resolution (GT pool_id + harvest map) → Tasks 4, 5. ✓
- Ingestor integration + order (after GT crawl) → Task 5. ✓
- Storage in fee_pct, no schema change → Task 5. ✓
- `fee_is_dynamic` derived on read → Task 7. ✓
- Selector/denominator pinning via real capture → Task 6. ✓
- Fail-open at every level → Tasks 3, 5 (guarded). ✓
- Offline TDD fixtures → Tasks 2, 3, 6. ✓
- Non-EVM CL deferred → not implemented (correct; out of scope). ✓
- VT frontend render → out of repo (noted in Task 7 / spec). ✓

**Placeholder scan:** the `0x...` pool addresses in Task 6's helper are
intentional fill-ins for a throwaway capture script (the task instructs filling
one real address each); the provisional Algebra selector/denominator are
explicitly pinned in Task 6. No other placeholders.

**Type consistency:** `fee_calldata(fam)`/`decode_fee(fam, ret)` (Task 2) used
identically in Task 3 and Task 6. `fetch_fees(rpcs, calls)` call shape
(`{pool_id, chain, address, fam}`) consistent between Tasks 3 and 5.
`resolve_pool_address(pool_id, chain, project, symbol, addr_map)` consistent
Tasks 5. `harvest_gt_addresses` key format `"{chain}|{NORMSYM}|{project}"`
consistent Tasks 4 and 5. `load_dex_fee_abi` keys (`families`,
`family_by_project`, `dynamic_families`) consistent Tasks 1, 5, 7.
