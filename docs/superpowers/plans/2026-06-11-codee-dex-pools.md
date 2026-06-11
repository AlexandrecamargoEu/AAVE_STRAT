# Codee DEX Pools Radar Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "DEX Pools" sub-tab listing every DEX pair pool (DEX/chain/pair/type/fee/TVL/vol 1d-7d/fee APY) with a per-pair Binance-pairability flag, so Paul/Guto pick dex↔cex targets.

**Architecture:** Spec `docs/superpowers/specs/2026-06-11-codee-dex-pools-design.md`. Second cut over the DefiLlama `/pools` response the ingestor ALREADY fetches per tick (zero extra network): filter to DEX-category pair pools (TVL ≥ $10k), classify type/fee via pure `services/dex/classify.py` (slug map + poolMeta markers), match pair legs against the full Binance coin list (new additive `"coins"` cache key), write replace-per-tick table `dex_pools_snapshot`, serve via `GET /api/codee/dex/pools`, render as a new Codee sub-tab. Lending pipeline untouched; DEX step fail-open.

**Tech Stack:** Python 3.13, pytest (`asyncio_mode=auto`, offline), aiosqlite, FastAPI/pydantic v2, vanilla JS.

**Where:** Primary `F:/codefee/Volume_tracker` (branch `codee-dex-pools` from `main`, paths `codee/…`). Mirror backend+tests to `F:/codefee/AAVE_STRAT` (strip `codee.` prefix; branch from `master`; do NOT stage its local `.gitignore`/`web/index.html`/`imagem.md` edits). Test cmd: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/ -q` (VT root, Bash).

**Repo facts the implementer needs:** migrations = single SQL file executed via `executescript` with `IF NOT EXISTS` (see `_MIGRATION_PATH` in `codee/db/sqlite_client.py` — append the new table there). The ingestor (`codee/services/pools/ingestor.py`) already holds `supply` (raw DefiLlama list) and `categories` (project→category dict, may be `{}` on fetch failure) inside `run_once`, plus a guarded Binance block computing `coins` (capital/config list) and a `_refresh_gas_cache` helper showing the extracted-method pattern. Codee sub-tab bar in `web/index.html` ~line 2652 (`data-codeetab` buttons); `VIEWS` object ~line 7985; per-view filter toggles pattern: `codeeWdrawOnly`.

---

### Task 1: Config + pure classification — `dex_types.json`, `services/dex/classify.py`

**Files:**
- Create: `codee/config/dex_types.json`
- Modify: `codee/config/config.py` (loader)
- Create: `codee/services/dex/__init__.py` (empty), `codee/services/dex/classify.py`
- Test: `codee/tests/test_dex_classify.py` (new), `codee/tests/test_config.py`

- [ ] **Step 1: failing tests** — create `codee/tests/test_dex_classify.py`:

```python
from codee.services.dex.classify import classify_pool_type, parse_fee_pct, cex_match

TYPES = {"uniswap-v3": "CL", "uniswap-v2": "AMM", "raydium-amm": "AMM",
         "curve-dex": "StableSwap", "joe-v2.2": "LB"}
MARKERS = {"Concentrated": "CL", "Standard": "AMM", "CL": "CL"}
WRAP = {"WETH": "ETH", "WBTC": "BTC", "USDBC": "USDC", "USDC.E": "USDC"}
COINS = {"ETH", "BTC", "USDC", "USDT", "PEPE"}


def test_type_slug_map_and_unknown():
    assert classify_pool_type("uniswap-v3", "0.3%", TYPES, MARKERS) == "CL"
    assert classify_pool_type("curve-dex", None, TYPES, MARKERS) == "StableSwap"
    assert classify_pool_type("some-new-dex", None, TYPES, MARKERS) == "?"


def test_type_meta_marker_beats_slug():
    # raydium-amm hosts BOTH kinds; poolMeta disambiguates per pool
    assert classify_pool_type("raydium-amm", "Concentrated", TYPES, MARKERS) == "CL"
    assert classify_pool_type("raydium-amm", "Standard - x", TYPES, MARKERS) == "AMM"
    assert classify_pool_type("pharaoh-v3", "CL 0.05%", TYPES, MARKERS) == "CL"


def test_fee_only_unambiguous_percent():
    assert parse_fee_pct("0.3%") == 0.3
    assert parse_fee_pct("CL 0.05%") == 0.05
    assert parse_fee_pct("0.01%") == 0.01
    assert parse_fee_pct("CL1 - 0.00") is None      # aerodrome tick-spacing, NOT a fee
    assert parse_fee_pct("Standard - 4") is None
    assert parse_fee_pct("100%") is None             # cetus junk guard: fee > 10% is not a tier
    assert parse_fee_pct(None) is None


def test_cex_match_states():
    assert cex_match("WETH-USDC", COINS, WRAP) == "full"      # wrapper fold both legs
    assert cex_match("PEPE-OBSCURETOKEN", COINS, WRAP) == "partial"
    assert cex_match("FOO-BAR", COINS, WRAP) == "none"
    assert cex_match("WETH-USDC", set(), WRAP) == "?"          # no Binance data -> never guess
    # tri-pool: full only if ALL legs match, else partial when any does
    assert cex_match("WETH-USDBC-USDT", COINS, WRAP) == "full"
    assert cex_match("WETH-FOO-USDT", COINS, WRAP) == "partial"
```

Append to `codee/tests/test_config.py`:

```python
def test_load_dex_types_shape():
    from codee.config.config import load_dex_types
    cfg = load_dex_types()
    assert cfg["type_by_project"]["uniswap-v3"] == "CL"
    assert cfg["meta_markers"]["Concentrated"] == "CL"
    assert cfg["wrapper_map"]["WETH"] == "ETH"
    assert "Dexes" in cfg["dex_categories"]
```

- [ ] **Step 2:** Run both files — expect ModuleNotFoundError / ImportError.

- [ ] **Step 3: create `codee/config/dex_types.json`** (exact content from the spec):

```json
{
  "type_by_project": {
    "uniswap-v3": "CL", "uniswap-v4": "CL", "pancakeswap-amm-v3": "CL",
    "aerodrome-slipstream": "CL", "orca-dex": "CL", "cetus-clmm": "CL",
    "sushiswap-v3": "CL", "camelot-v3": "CL", "hyperswap-v3": "CL",
    "pharaoh-v3": "CL", "ramses-hl": "CL", "shadow-exchange-clmm": "CL",
    "blackhole-clmm": "CL", "supernova-cl": "CL", "alien-base-v3": "CL",
    "project-x": "CL",
    "uniswap-v2": "AMM", "quickswap-dex": "AMM", "aerodrome": "AMM",
    "raydium-amm": "AMM",
    "curve-dex": "StableSwap", "mento-v3": "StableSwap",
    "balancer-v2": "Weighted", "balancer-v3": "Weighted",
    "joe-v2.1": "LB", "joe-v2.2": "LB"
  },
  "meta_markers": { "Concentrated": "CL", "Standard": "AMM", "CL": "CL" },
  "wrapper_map": { "WETH": "ETH", "WBTC": "BTC", "BTCB": "BTC", "BTC.B": "BTC",
                   "CBBTC": "BTC", "CBETH": "ETH", "WSTETH": "ETH", "STETH": "ETH",
                   "WBNB": "BNB", "WAVAX": "AVAX", "WMATIC": "POL", "WPOL": "POL",
                   "WSOL": "SOL", "USDBC": "USDC", "USDC.E": "USDC", "USDT.E": "USDT" },
  "dex_categories": ["Dexes", "Dexs", "DEX"]
}
```

Loader in `codee/config/config.py` (after `load_ir_models` if present, else after `load_gas_config`):

```python
@lru_cache(maxsize=1)
def load_dex_types() -> dict:
    return _load_json("dex_types.json")
```

- [ ] **Step 4: implement `codee/services/dex/classify.py`** (+ empty `__init__.py`):

```python
"""Pure DEX-pool classification. NO I/O — analyzer-twin (config dicts injected).

Type: poolMeta markers win over the project-slug map (raydium-amm hosts both
Concentrated and Standard pools and labels each in poolMeta); unknown -> '?'.
Fee: only unambiguous percent patterns ("0.3%", "CL 0.05%") — aerodrome's
"CL1 - 0.00" is tick-spacing-like, dynamic-fee DEXes have nothing: both -> None,
never guessed. CEX match: fold wrappers (WETH->ETH), then membership in the full
Binance coin list; empty list (keyless dev) -> '?' for everything."""
import re

from codee.config.config import normalize_symbol

_FEE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_MAX_FEE_PCT = 10.0   # fee tiers above this are adapter junk (cetus "100%"), not fees


def classify_pool_type(project: str, pool_meta: str | None,
                       type_by_project: dict, meta_markers: dict) -> str:
    meta = pool_meta or ""
    for marker, ptype in meta_markers.items():
        if meta.startswith(marker):
            return ptype
    return type_by_project.get(project, "?")


def parse_fee_pct(pool_meta: str | None) -> float | None:
    if not pool_meta:
        return None
    m = _FEE_RE.search(pool_meta)
    if not m:
        return None
    fee = float(m.group(1))
    return fee if 0 < fee <= _MAX_FEE_PCT else None


def cex_match(symbol: str, binance_coins: set, wrapper_map: dict) -> str:
    if not binance_coins:
        return "?"
    legs = [l for l in (symbol or "").split("-") if l]
    if not legs:
        return "?"
    folded = [wrapper_map.get(normalize_symbol(l), normalize_symbol(l)) for l in legs]
    hits = sum(1 for f in folded if f in binance_coins)
    if hits == len(folded):
        return "full"
    return "partial" if hits else "none"
```

- [ ] **Step 5:** Run both test files + full suite — ALL PASS. Commit:

```bash
git add codee/config/dex_types.json codee/config/config.py codee/services/dex/ codee/tests/test_dex_classify.py codee/tests/test_config.py
git commit -m "dex-1: dex_types config + pure type/fee/cex-match classification"
```

---

### Task 2: Binance full coin list in the withdraw cache

**Files:**
- Modify: `codee/sources/binance/withdraw.py`, `codee/services/pools/ingestor.py`
- Test: `codee/tests/test_binance_withdraw.py`, `codee/tests/test_pools_ingestor.py`

- [ ] **Step 1: failing tests** — append to `codee/tests/test_binance_withdraw.py`:

```python
from codee.sources.binance.withdraw import build_coin_set

def test_build_coin_set_collects_all_symbols():
    raw = [{"coin": "BTC"}, {"coin": "PEPE"}, {"coin": None}, {}]
    assert build_coin_set(raw) == ["BTC", "PEPE"]   # sorted, falsy skipped
```

Append to `codee/tests/test_pools_ingestor.py` (reuse `StubBinance`, `StubGas`, `_supply_pool`, `_borrow_pool`, `StubDefiLlama`, `StubMerkl`):

```python
async def test_ingestor_caches_full_binance_coin_list(db, tmp_path, monkeypatch):
    import json as _json
    from codee.config.config import settings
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
```

- [ ] **Step 2:** Run — FAIL (ImportError / KeyError "coins").

- [ ] **Step 3: implement** — append to `codee/sources/binance/withdraw.py`:

```python
def build_coin_set(coin_list: list[dict]) -> list[str]:
    """Sorted list of EVERY Binance coin symbol (~871) — feeds the DEX pair
    CEX-pairability flag (full/partial/none)."""
    return sorted({c["coin"] for c in coin_list if c.get("coin")})
```

In the ingestor's Binance block, extend the import line with `build_coin_set` and the written JSON dict with `"coins": build_coin_set(coins),` (next to the fees/mins keys).

- [ ] **Step 4:** Run both files + full suite — ALL PASS (existing cache tests unaffected: additive key). Commit:

```bash
git add codee/sources/binance/withdraw.py codee/services/pools/ingestor.py codee/tests/test_binance_withdraw.py codee/tests/test_pools_ingestor.py
git commit -m "dex-2: cache the full Binance coin list (CEX-pairability input)"
```

---

### Task 3: DB table + ingest step `_refresh_dex_snapshot`

**Files:**
- Modify: the migrations SQL file referenced by `_MIGRATION_PATH` in `codee/db/sqlite_client.py` (locate it; append)
- Modify: `codee/services/pools/ingestor.py`
- Test: `codee/tests/test_pools_ingestor.py`

- [ ] **Step 1: failing tests** — append to `codee/tests/test_pools_ingestor.py`:

```python
def _dex_pool(uuid, chain, project, symbol, tvl=500_000, vol1=120_000, vol7=800_000,
              meta="0.3%", apy=12.5):
    return {"pool": uuid, "chain": chain, "project": project, "symbol": symbol,
            "tvlUsd": tvl, "volumeUsd1d": vol1, "volumeUsd7d": vol7,
            "poolMeta": meta, "apyBase": apy, "apyReward": None}


class StubDefiLlamaCats(StubDefiLlama):
    """StubDefiLlama whose protocol-categories fetch returns a fixed dict."""
    def __init__(self, supply, borrow, cats):
        super().__init__(supply, borrow)
        self._cats = cats
    async def fetch_protocol_categories(self):
        return self._cats


async def test_ingestor_writes_dex_snapshot(db, tmp_path, monkeypatch):
    import json as _json
    from codee.config.config import settings
    bw = tmp_path / "bw.json"
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(bw), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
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
    from codee.config.config import settings
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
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
    # tick 3: categories cache empty -> step SKIPPED, previous table kept (fail-open)
    ing3 = PoolsIngestor(db, StubDefiLlamaCats([_dex_pool("dX", "Base", "uniswap-v3", "A-B")],
                                               [], {}),
                         StubMerkl([]), gas=StubGas())
    await ing3.run_once(ts=3)
    rows = await db.fetch_all("SELECT pool_id FROM dex_pools_snapshot")
    assert rows == [("d9",)]
```

NOTE: check how the existing `StubDefiLlama` exposes `fetch_protocol_categories` — if it already returns a dict attribute, adapt `StubDefiLlamaCats` accordingly (read the stub class first).

- [ ] **Step 2:** Run — FAIL (`no such table: dex_pools_snapshot`).

- [ ] **Step 3: migration** — append to the migrations SQL file (path = `_MIGRATION_PATH`):

```sql
CREATE TABLE IF NOT EXISTS dex_pools_snapshot (
  pool_id    TEXT PRIMARY KEY,
  chain      TEXT NOT NULL,
  project    TEXT NOT NULL,
  symbol     TEXT NOT NULL,
  pool_type  TEXT NOT NULL,
  fee_pct    REAL,
  tvl_usd    REAL NOT NULL,
  volume_1d  REAL,
  volume_7d  REAL,
  apy_base   REAL,
  cex_match  TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);
```

- [ ] **Step 4: ingest step** — in `codee/services/pools/ingestor.py`:

Imports: add `load_dex_types` to the config import line; add `from codee.services.dex.classify import classify_pool_type, parse_fee_pct, cex_match`.

In `run_once`, AFTER the Binance cache block (so the coins list is fresh) add:

```python
        # DEX pair pools -> dex_pools_snapshot (Paul's dex<->cex radar). Second cut
        # over the SAME DefiLlama payload — zero extra network. Fail-open: any error
        # (or a missing categories fetch) keeps the previous table and never touches
        # the lending tick.
        try:
            if categories:
                await self._refresh_dex_snapshot(supply, categories, ts)
            else:
                log.warning("[Ingestor] no protocol categories — DEX snapshot kept from last tick")
        except Exception:
            log.exception("[Ingestor] DEX snapshot refresh failed (non-fatal)")
```

New method on `PoolsIngestor`:

```python
    async def _refresh_dex_snapshot(self, supply: list[dict], categories: dict, ts: int) -> None:
        cfg = load_dex_types()
        dex_cats = set(cfg["dex_categories"])
        try:
            coins = set(json.loads(Path(settings.BINANCE_WITHDRAW_CACHE).read_text()).get("coins") or [])
        except Exception:
            coins = set()
        rows = []
        for p in supply:
            if categories.get(p.get("project")) not in dex_cats:
                continue
            sym = p.get("symbol") or ""
            if "-" not in sym:
                continue
            if (p.get("tvlUsd") or 0) < 10_000:
                continue
            rows.append((
                p["pool"], p.get("chain") or "", p["project"], sym,
                classify_pool_type(p["project"], p.get("poolMeta"),
                                   cfg["type_by_project"], cfg["meta_markers"]),
                parse_fee_pct(p.get("poolMeta")),
                float(p.get("tvlUsd") or 0),
                p.get("volumeUsd1d"), p.get("volumeUsd7d"), p.get("apyBase"),
                cex_match(sym, coins, cfg["wrapper_map"]), ts,
            ))
        await self.db.execute("DELETE FROM dex_pools_snapshot")
        if rows:
            await self.db.executemany(
                "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
                " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
```

(Duplicate `pool` ids cannot collide post-DELETE within a tick — DefiLlama UUIDs are unique per pool. `json`, `Path`, `settings`, `log` already imported.)

- [ ] **Step 5:** Run ingestor tests + FULL suite — ALL PASS. Commit:

```bash
git add codee/db/ codee/services/pools/ingestor.py codee/tests/test_pools_ingestor.py
git commit -m "dex-3: dex_pools_snapshot table + replace-per-tick ingest step (fail-open)"
```

---

### Task 4: API — `GET /api/codee/dex/pools`

**Files:**
- Modify: `codee/services/api/models.py`, `codee/services/api/router.py`
- Test: `codee/tests/test_api.py`

- [ ] **Step 1: failing test** — append to `codee/tests/test_api.py` (use the file's `app` fixture pattern; seed `dex_pools_snapshot` directly via `db.executemany` with the INSERT from Task 3):

```python
async def test_dex_pools_endpoint_sorted_by_volume_nulls_last(app):
    app_, db = app
    await db.executemany(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [("a", "Base", "uniswap-v3", "WETH-USDC", "CL", 0.05, 9e7, 1e8, 9e8, 114.4, "full", 1),
         ("b", "Solana", "raydium-amm", "SOL-USDC", "AMM", None, 5e6, 2e8, 1e9, 30.0, "full", 1),
         ("c", "Base", "uniswap-v2", "FOO-BAR", "AMM", None, 2e5, None, None, 1.0, "none", 1)])
    from httpx import AsyncClient, ASGITransport
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        resp = await cli.get("/api/codee/dex/pools")
    assert resp.status_code == 200
    rows = resp.json()
    assert [r["pool_id"] for r in rows] == ["b", "a", "c"]   # vol desc, null last
    r = rows[1]
    assert r["fee_pct"] == 0.05 and r["pool_type"] == "CL" and r["cex_match"] == "full"
    assert rows[2]["volume_1d"] is None and rows[2]["fee_pct"] is None
```

(Adapt the `app` fixture unpacking to the file's actual pattern — read its neighbors first.)

- [ ] **Step 2:** Run — FAIL 404.

- [ ] **Step 3: model** — append to `codee/services/api/models.py`:

```python
class DexPool(BaseModel):
    """One DEX pair pool (dex<->cex radar)."""
    pool_id: str
    chain: str
    project: str
    symbol: str                  # the pair, e.g. WETH-USDC
    pool_type: str               # CL | AMM | StableSwap | Weighted | LB | ?
    fee_pct: float | None        # trading fee tier; None = protocol doesn't expose it
    tvl_usd: float
    volume_1d: float | None
    volume_7d: float | None
    apy_base: float | None       # fee APY (DefiLlama, trading fees only)
    cex_match: str               # full | partial | none | ?
    updated_at: int
```

- [ ] **Step 4: endpoint** — in `codee/services/api/router.py` (import `DexPool`; place after `routes_multihop`):

```python
@router.get("/dex/pools", response_model=list[DexPool])
async def dex_pools(db: SqliteClient = Depends(get_db), limit: int = Query(500, le=2000)):
    """DEX pair pools (dex<->cex radar), volume-1d descending, unknown volume last."""
    rows = await db.fetch_all("""
        SELECT pool_id, chain, project, symbol, pool_type, fee_pct, tvl_usd,
               volume_1d, volume_7d, apy_base, cex_match, updated_at
        FROM dex_pools_snapshot
        ORDER BY volume_1d DESC NULLS LAST
        LIMIT ?
    """, (limit,))
    return [DexPool(pool_id=r[0], chain=r[1], project=r[2], symbol=r[3], pool_type=r[4],
                    fee_pct=r[5], tvl_usd=r[6], volume_1d=r[7], volume_7d=r[8],
                    apy_base=r[9], cex_match=r[10], updated_at=r[11]) for r in rows]
```

- [ ] **Step 5:** Run API tests + full suite — ALL PASS. Commit:

```bash
git add codee/services/api/models.py codee/services/api/router.py codee/tests/test_api.py
git commit -m "dex-4: GET /api/codee/dex/pools (volume-sorted, nulls last)"
```

---

### Task 5: VT frontend — DEX Pools sub-tab

**Files (ONLY):** `F:/codefee/Volume_tracker/web/index.html`

- [ ] **Step 1: tab button** — in the codee sub-tab bar (~line 2652, `data-codeetab` buttons), after Multi-Hop:

```html
            <button class="mm-routes-tab" data-codeetab="dex">DEX Pools</button>
```

- [ ] **Step 2: `VIEWS.dex` entry** — add to the `VIEWS` object (after `multihop`):

```js
    dex: {
      cols: ['DEX', 'Chain', 'Pair', 'Type', 'Fee', 'TVL', 'Vol 1d', 'Vol 7d', 'Fee APY', 'CEX'],
      ralign: [4, 5, 6, 7, 8],
      path: '/dex/pools?limit=500',
      caveat: 'Fee APY = trading fees (DefiLlama, self-reported adapters); IL not modeled; type/fee derived — "?"/"—" = unknown, never guessed.',
      empty: 'No DEX pools yet — first ingest tick after deploy populates this.',
      liq: (d) => d.tvl_usd,
      asset: (d) => d.symbol,
      row: (d) => `<td>${d.project}</td><td>${d.chain}</td><td>${d.symbol}</td>
        <td>${d.pool_type}</td>
        <td class="r">${d.fee_pct == null ? '—' : d.fee_pct + '%'}</td>
        <td class="r">${codeeFmtTvl(d.tvl_usd)}</td>
        <td class="r">${d.volume_1d == null ? '—' : codeeFmtTvl(d.volume_1d)}</td>
        <td class="r">${d.volume_7d == null ? '—' : codeeFmtTvl(d.volume_7d)}</td>
        <td class="r">${codeeFmtApy(d.apy_base)}</td>
        <td>${codeeCexIcon(d.cex_match)}</td>`,
    },
```

- [ ] **Step 3: CEX icon helper + toggle** — near the other codee helpers:

```js
  function codeeCexIcon(m) {
    if (m === 'full') return '<span style="color:#02C076" title="both legs tradable on Binance">✓</span>';
    if (m === 'partial') return '<span style="color:#F0B90B" title="one leg not on Binance">◐</span>';
    if (m === 'none') return '<span style="color:#848e9c" title="no leg on Binance">✗</span>';
    return '<span style="color:#848e9c" title="no Binance data">?</span>';
  }
```

Toggle: locate the existing "withdrawable only" checkbox markup + its `codeeWdrawOnly` wiring; clone the pattern as `codeeCexOnly` with label **"CEX-pairable only"**, and in `renderCodeeTable`'s filter chain add (next to the `codeeWdrawOnly` filter):

```js
    if (codeeCexOnly) {
      // cex_match only exists on the dex view -> no-op elsewhere
      rows = rows.filter((d) => d.cex_match === undefined || d.cex_match === 'full');
    }
```

- [ ] **Step 4: row-click guard** — the dex rows have no `cost_breakdown`, so `renderCodeeTable`'s clickable-row logic already skips them (verify: the `d.cost_breakdown ?` ternary). No change expected; confirm by reading.

- [ ] **Step 5: visual check** — Playwright on `file:///F:/codefee/Volume_tracker/web/index.html`: inject a fake row via `codeeViewRows`-style table render or simply call `renderCodeeTable('dex', [fake rows incl. each cex_match state and null fee/volume])` via `browser_evaluate` (the function is IIFE-internal — if unreachable, verify by code reading + a quick `python -m http.server` + clicking the tab against the prod API instead). Confirm: columns render, icons colored, '—' on nulls, slider + pair search + CEX toggle filter the rows.

- [ ] **Step 6: Commit**

```bash
git add web/index.html
git commit -m "dex-5: DEX Pools sub-tab — type/fee/volume columns, CEX pairability icons + toggle"
```

---

### Task 6: Mirror backend to AAVE_STRAT + suites

- [ ] **Step 1:** Mirror Tasks 1–4 files into `F:/codefee/AAVE_STRAT` (strip `codee.` import prefix): `config/dex_types.json`, `config/config.py` (loader), `services/dex/` (new), `sources/binance/withdraw.py` (build_coin_set), `services/pools/ingestor.py` (coins key + dex step), the migrations SQL append, `services/api/models.py` + `router.py`, tests `test_dex_classify.py` (new), `test_config.py`, `test_binance_withdraw.py`, `test_pools_ingestor.py`, `test_api.py` (adapt fixtures to that repo's patterns — read each before editing). Do NOT stage `.gitignore`/`web/index.html`/`imagem.md`.
- [ ] **Step 2:** `cd F:/codefee/AAVE_STRAT && PYTHONIOENCODING=utf-8 .venv/Scripts/pytest -q` — ALL PASS (+~10 tests).
- [ ] **Step 3:** Commit mirror: `git commit -m "DEX pools radar (mirror): classification + snapshot table + endpoint"`.
- [ ] **Step 4:** Re-run VT full suite — green.

---

### Task 7: Merge + deploy + live verify

- [ ] **Step 1:** Merge `codee-dex-pools` → VT `main`, mirror branch → AAVE_STRAT `master` (stash that repo's local edits around the merge). Suites green post-merge.
- [ ] **Step 2:** Deploy via `scripts/_deploy.py`; restart included. Migration runs at startup (`apply_migrations` is idempotent).
- [ ] **Step 3: Live verify (port 8000):** after first tick, `GET /api/codee/dex/pools?limit=10` → top rows are majors (uniswap-v3 WETH-USDC class, volume populated); fee populated on uni-style rows, `—`/null on curve-style; `cex_match='full'` on WETH-USDC, `none/partial` on exotic pairs; lending endpoints unchanged (`/health` ok, `/routes/passive` 200). Dashboard: DEX Pools tab renders, toggle + slider + pair search work (hard-refresh).
- [ ] **Step 4:** Update `docs/codee-backlog.md` (both repos) + memory: DEX radar DONE + deployed; capacity feature still parked next in line.
