# Codee GeckoTerminal 2nd DEX Source Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fill the DEX radar's coverage gap (Meteora, SunSwap, PumpSwap, Humidifi, Rhea, Hydrex… ≈ $350-390M/day) by ingesting GeckoTerminal top-pools-per-network as a SECONDARY source, with family-level dedup against DefiLlama so nothing is double-listed (Paul's hard requirement).

**Architecture:** Spec `docs/superpowers/specs/2026-06-12-codee-geckoterminal-design.md` (all constraints PoC-measured: chain-suffixed GT dex ids → family-prefix dedup; near-intents → exclude list; real rate limit → 3.5s throttle + 65s backoff; wash volume → liquidity row floor; fee parseable from GT pool names). New `sources/geckoterminal/` (client + pure parser), `_refresh_gt_pools` ingest step writing `source='gt'` rows into the existing `dex_pools_snapshot` (llama step becomes source-scoped), additive `source` column end-to-end, ᴳᵀ marker in the UI.

**Tech Stack:** Python 3.13, aiohttp, pytest (`asyncio_mode=auto`, offline), aiosqlite, pydantic v2, vanilla JS.

**Where:** Primary `F:/codefee/Volume_tracker` (branch `codee-gt-source` from `main`, paths `codee/…`). Mirror backend+tests to `F:/codefee/AAVE_STRAT` (strip `codee.`; branch from `master`). Test cmd (Bash, VT root): `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/ -q`.

**⚠ Working-tree hazards:** VT `web/index.html` has the maintainer's UNCOMMITTED WIP (`.sd-pair-icon` CSS + svg) — Task 6 documents the patch-split procedure; NEVER stage those hunks. AAVE_STRAT has local edits in `.gitignore`/`web/index.html`/`imagem.md` — never stage.

**PoC anchors used in tests** (from `scripts/poc_geckoterminal.py`, AAVE_STRAT repo): GT pool shape (`attributes.{name,address,reserve_in_usd,volume_usd.h24}`, `relationships.dex.data.id`); observed dex ids `uniswap-v4-base`, `aerodrome-slipstream-3`, `curve-base` (covered), `hydrex-integral`, `meteora-damm-v2`, `pumpswap`, `sunswap-v3` (gap); junk pool SPCX/SOL $100M vol on $0.0005 liq.

---

### Task 1: Config — `gt_source.json` + loader, `dex_types.json` gap-DEX types, `family_covered` helper

**Files:**
- Create: `codee/config/gt_source.json`
- Modify: `codee/config/config.py` (loader), `codee/config/dex_types.json` (gap DEX types)
- Modify: `codee/services/dex/classify.py` (add `family_covered`)
- Test: `codee/tests/test_config.py`, `codee/tests/test_dex_classify.py`

- [ ] **Step 1: failing tests.** Append to `codee/tests/test_config.py`:

```python
def test_load_gt_source_shape():
    from codee.config.config import load_gt_source
    cfg = load_gt_source()
    assert cfg["networks"]["solana"] == "Solana"
    assert cfg["networks"]["sui-network"] == "Sui"      # PoC: 'sui' 404s
    assert "uniswap" in cfg["covered_families"]
    assert "near-intents" in cfg["exclude_dexes"]
    for k in ("page_cap", "vol_stop_usd", "liq_floor_usd", "throttle_s"):
        assert cfg[k] > 0
```

Append to `codee/tests/test_dex_classify.py`:

```python
from codee.services.dex.classify import family_covered

def test_family_covered_poc_anchors():
    fams = ["uniswap", "aerodrome", "curve", "raydium", "orca"]
    # chain-suffixed variants ARE covered (the Base dupe lesson: ~100 escapes w/ exact ids)
    assert family_covered("uniswap-v4-base", fams)
    assert family_covered("aerodrome-slipstream-3", fams)
    assert family_covered("curve-base", fams)
    assert family_covered("orca", fams)
    # gap DEXes are NOT
    assert not family_covered("hydrex-integral", fams)
    assert not family_covered("meteora-damm-v2", fams)
    assert not family_covered("pumpswap", fams)
    # boundary: 'curvex' is a different protocol, not the curve family
    assert not family_covered("curvex", fams)


def test_gt_dex_types_known_gap_dexes():
    from codee.config.config import load_dex_types
    t = load_dex_types()["type_by_project"]
    assert t["meteora-dlmm"] == "LB" and t["meteora-damm-v2"] == "AMM"
    assert t["pumpswap"] == "AMM" and t["sunswap-v3"] == "CL"
```

- [ ] **Step 2:** Run both files — FAIL (ImportError).
`cd F:/codefee/Volume_tracker && PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_config.py codee/tests/test_dex_classify.py -q`

- [ ] **Step 3: create `codee/config/gt_source.json`:**

```json
{
  "networks": {
    "solana": "Solana", "tron": "Tron", "near": "Near", "sui-network": "Sui",
    "aptos": "Aptos", "ton": "TON", "starknet-alpha": "Starknet",
    "hyperevm": "Hyperliquid L1",
    "eth": "Ethereum", "base": "Base", "bsc": "BSC", "arbitrum": "Arbitrum",
    "optimism": "OP Mainnet", "polygon_pos": "Polygon", "avax": "Avalanche"
  },
  "covered_families": ["uniswap", "pancakeswap", "aerodrome", "curve", "raydium",
    "orca", "fluid", "cetus", "sushiswap", "camelot", "quickswap", "balancer",
    "velodrome", "joe", "lfj", "pharaoh", "ramses", "shadow", "blackhole",
    "thena", "pangolin", "sparkdex", "hydration", "thala", "hyperion", "turbos",
    "bluefin", "ekubo", "alien-base", "hyperswap", "project-x", "supernova",
    "mento", "kodiak", "merchant-moe", "osmosis"],
  "exclude_dexes": ["near-intents"],
  "page_cap": 25,
  "vol_stop_usd": 10000,
  "liq_floor_usd": 10000,
  "throttle_s": 3.5
}
```

Loader in `codee/config/config.py` (after `load_dex_types`):

```python
@lru_cache(maxsize=1)
def load_gt_source() -> dict:
    return _load_json("gt_source.json")
```

Add to `codee/config/dex_types.json` `type_by_project` (keep existing entries):

```json
    "meteora-dlmm": "LB", "meteora-damm-v2": "AMM", "meteora": "AMM",
    "pumpswap": "AMM", "sunswap-v3": "CL", "sunswap-v2": "AMM",
    "rhea-finance": "AMM"
```

- [ ] **Step 4: `family_covered`** — append to `codee/services/dex/classify.py`:

```python
def family_covered(dex_id: str, families: list[str]) -> bool:
    """True when a GT dex id belongs to a DefiLlama-covered DEX family.
    GT suffixes ids per chain/version (uniswap-v4-base, aerodrome-slipstream-3,
    curve-base) — exact-id matching let ~100 dupes through on Base (PoC 12-jun).
    Boundary-aware prefix: 'curve-base' matches family 'curve'; 'curvex' does NOT."""
    for f in families:
        if dex_id == f or dex_id.startswith(f + "-") or dex_id.startswith(f + "_"):
            return True
    return False
```

- [ ] **Step 5:** Run both test files + FULL suite — ALL PASS. Commit:

```bash
git add codee/config/gt_source.json codee/config/config.py codee/config/dex_types.json codee/services/dex/classify.py codee/tests/test_config.py codee/tests/test_dex_classify.py
git commit -m "gt-1: gt_source config + family-level dedup helper + gap-DEX types"
```

---

### Task 2: GT source — client + pure parser

**Files:**
- Create: `codee/sources/geckoterminal/__init__.py` (empty), `client.py`, `parse.py`
- Test: `codee/tests/test_geckoterminal.py` (new)

- [ ] **Step 1: failing tests** — create `codee/tests/test_geckoterminal.py`:

```python
import pytest
from codee.sources.geckoterminal.parse import parse_gt_pool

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
    assert p["fee_pct"] == 0.05                   # parsed from the GT name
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
```

NOTE on the third test: malformed STRUCTURE → None; missing reserve → 0.0 (tvl is NOT NULL
in the table; a 0 fails the $10k floor naturally). Missing volume → None (nullable column).

- [ ] **Step 2:** Run — FAIL (ModuleNotFoundError).

- [ ] **Step 3: implement `codee/sources/geckoterminal/parse.py`:**

```python
"""Pure parsing of GeckoTerminal pool payloads. NO I/O.

GT names look like "WETH / USDC 0.05%" — the trailing token of the last leg may
be a fee tier; it feeds parse_fee_pct and is stripped from the pair symbol.
IMPORTANT: the GT name is NOT poolMeta — type classification must receive
pool_meta=None for GT rows (a token literally named "CLOUD" would otherwise
trip the "CL" prefix marker)."""
from codee.services.dex.classify import parse_fee_pct


def parse_gt_pool(raw: dict, gt_network: str, chain: str) -> dict | None:
    try:
        a = raw["attributes"]
        dex = raw["relationships"]["dex"]["data"]["id"]
        address = a["address"]
    except (KeyError, TypeError):
        return None
    name = a.get("name") or ""
    legs = [s.strip() for s in name.split(" / ")]
    if len(legs) < 2:
        return None
    fee = parse_fee_pct(name)
    last = legs[-1].split()
    if len(last) > 1 and last[-1].endswith("%"):
        legs[-1] = " ".join(last[:-1])           # strip the fee token from the pair
    symbol = "-".join(l.replace(" ", "") for l in legs)

    def _f(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    vol = _f((a.get("volume_usd") or {}).get("h24"))
    return {
        "pool_id": f"gt:{gt_network}:{address}",
        "chain": chain, "project": dex, "symbol": symbol, "fee_pct": fee,
        "tvl_usd": _f(a.get("reserve_in_usd")) or 0.0,
        "volume_1d": vol, "volume_7d": None, "apy_base": None,
    }
```

`codee/sources/geckoterminal/client.py` (+ empty `__init__.py`):

```python
"""GeckoTerminal HTTP client (public, keyless). HTTP-only per the sources rule.

Rate limit is stricter than the documented 30/min (PoC 12-jun: 429s at 24/min)
— the CALLER throttles between calls and backs off on RateLimited; this client
only distinguishes 429 from other failures."""
import aiohttp

BASE_URL = "https://api.geckoterminal.com/api/v2"
DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=30)


class RateLimited(Exception):
    pass


class GeckoTerminalClient:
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

    async def fetch_network_pools(self, network: str, page: int) -> list[dict]:
        """One page (20 pools, sorted by 24h volume desc). Raises RateLimited on
        429, aiohttp errors otherwise — the ingest step decides what to do."""
        assert self._session is not None, "use as async context manager"
        url = f"{BASE_URL}/networks/{network}/pools"
        async with self._session.get(url, params={"page": page},
                                     headers={"Accept": "application/json"}) as resp:
            if resp.status == 429:
                raise RateLimited(network)
            resp.raise_for_status()
            data = await resp.json(content_type=None)
            return data.get("data") or []
```

- [ ] **Step 4:** Run test file + full suite — ALL PASS. Commit:

```bash
git add codee/sources/geckoterminal/ codee/tests/test_geckoterminal.py
git commit -m "gt-2: GeckoTerminal client + pure pool parser (fee from name, GT name is NOT poolMeta)"
```

---

### Task 3: Schema — `source` column + source-scoped llama refresh

**Files:**
- Modify: the migrations SQL (`codee/db/migrations/001_initial_schema.sql`): add `source` to the CREATE
- Modify: `codee/db/sqlite_client.py` (`apply_migrations`: idempotent ALTER for existing DBs)
- Modify: `codee/services/pools/ingestor.py` (`_refresh_dex_snapshot`: scoped DELETE + source in INSERT)
- Test: `codee/tests/test_db.py` (or wherever migration tests live — READ first), `codee/tests/test_pools_ingestor.py`

- [ ] **Step 1: failing tests.** Append to `codee/tests/test_pools_ingestor.py`:

```python
async def test_llama_dex_refresh_is_source_scoped(db, tmp_path, monkeypatch):
    """The DefiLlama dex step must only replace source='llama' rows — GT rows
    written by the other step survive a llama refresh."""
    from codee.config.config import settings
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
```

- [ ] **Step 2:** Run — FAIL (`no column named source` / OperationalError).

- [ ] **Step 3: implement.**

a) In the migrations SQL, inside the `dex_pools_snapshot` CREATE, add after `cex_match`:

```sql
  source     TEXT NOT NULL DEFAULT 'llama',
```

b) In `codee/db/sqlite_client.py` `apply_migrations`, AFTER the `executescript`:

```python
        # In-place upgrades for columns added after a table first shipped.
        # SQLite has no IF NOT EXISTS for columns — duplicate-column is the
        # idempotency signal.
        try:
            await self._conn.execute(
                "ALTER TABLE dex_pools_snapshot ADD COLUMN source TEXT NOT NULL DEFAULT 'llama'")
        except Exception as e:
            if "duplicate column" not in str(e).lower():
                raise
        await self._conn.commit()
```

c) In `_refresh_dex_snapshot` (ingestor): `DELETE FROM dex_pools_snapshot` →
`DELETE FROM dex_pools_snapshot WHERE source='llama'`; the INSERT gains the column —
column list adds `source` before `updated_at`, VALUES gains one `?`, and each row tuple
gains `"llama"` before `ts`.

- [ ] **Step 4:** Run ingestor + db tests + FULL suite — ALL PASS (the Task-4-of-dex-plan
replace test still passes: it only used llama rows). Commit:

```bash
git add codee/db/ codee/services/pools/ingestor.py codee/tests/test_pools_ingestor.py
git commit -m "gt-3: source column (idempotent in-place upgrade) + source-scoped llama dex refresh"
```

---

### Task 4: Ingest step `_refresh_gt_pools` (pagination, backoff, filters, dedup, audit)

**Files:**
- Modify: `codee/services/pools/ingestor.py`
- Test: `codee/tests/test_pools_ingestor.py`

- [ ] **Step 1: failing tests** — append to `codee/tests/test_pools_ingestor.py`:

```python
def _gt_raw(dex, name, reserve, vol, addr):
    return {"attributes": {"name": name, "address": addr, "reserve_in_usd": reserve,
                           "volume_usd": {"h24": vol}},
            "relationships": {"dex": {"data": {"id": dex}}}}


class StubGT:
    """pages: {network: [page1_list, page2_list, ...]}; raises like the real client."""
    def __init__(self, pages, rate_limited_on=None):
        self.pages = pages
        self.rate_limited_on = rate_limited_on or set()   # {(network, page)}
        self.calls = []
        self.sleeps = []
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def fetch_network_pools(self, network, page):
        from codee.sources.geckoterminal.client import RateLimited
        self.calls.append((network, page))
        if (network, page) in self.rate_limited_on:
            self.rate_limited_on.discard((network, page))   # succeed on retry
            raise RateLimited(network)
        plist = self.pages.get(network, [])
        return plist[page - 1] if page <= len(plist) else []


def _gt_settings(monkeypatch, tmp_path):
    from codee.config.config import settings
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "bw.json"), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "gp.json"), raising=False)
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(tmp_path / "pc.json"), raising=False)


async def test_gt_step_filters_dedups_and_writes(db, tmp_path, monkeypatch):
    _gt_settings(monkeypatch, tmp_path)
    monkeypatch.setattr("codee.services.pools.ingestor.GT_SLEEP_S", 0, raising=False)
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
    monkeypatch.setattr("codee.services.pools.ingestor.GT_SLEEP_S", 0, raising=False)
    monkeypatch.setattr("codee.services.pools.ingestor.GT_BACKOFF_S", 0, raising=False)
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
    monkeypatch.setattr("codee.services.pools.ingestor.GT_SLEEP_S", 0, raising=False)
    # llama side writes foodex on Base; GT side brings foodex-base same pair ->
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
```

NOTE: the StubGT networks dict means `_refresh_gt_pools` must iterate ONLY networks present
in… no — it iterates the CONFIG networks; the stub returns [] for unknown networks, which
ends those networks at page 1 harmlessly. Tests rely on that.

- [ ] **Step 2:** Run — FAIL (`unexpected keyword argument 'gt'`).

- [ ] **Step 3: implement** in `codee/services/pools/ingestor.py`:

Imports: add `load_gt_source` to the config import; `family_covered` to the classify import;
new `from codee.sources.geckoterminal.client import GeckoTerminalClient, RateLimited` and
`from codee.sources.geckoterminal.parse import parse_gt_pool`. Module-level constants (read at CALL time so tests can monkeypatch them):
```python
GT_SLEEP_S = None     # None -> use config throttle_s; tests pin 0
GT_BACKOFF_S = 65     # sleep after a 429 before the single retry; tests pin 0
```
(`sleep_s = GT_SLEEP_S if GT_SLEEP_S is not None else cfg["throttle_s"]`).

`__init__` gains `gt=None` → `self._gt = gt`.

In `run_once`, AFTER the `_refresh_dex_snapshot` guarded block:

```python
        # GeckoTerminal gap-fill (source='gt') — only DEX families DefiLlama
        # doesn't cover (Paul: never double-list). Fail-open at every level.
        try:
            await self._refresh_gt_pools(ts)
        except Exception:
            log.exception("[Ingestor] GT pools refresh failed (non-fatal)")
```

New method:

```python
    async def _refresh_gt_pools(self, ts: int) -> None:
        """Adaptive top-pools-per-network from GeckoTerminal. Early-stop when a
        whole page is under vol_stop_usd (pages are volume-sorted); liquidity
        row floor (volume is fakeable, liquidity isn't); exclude list; family
        dedup vs covered_families; audit-warn on suspected dupes (never block).
        Reads BINANCE_WITHDRAW_CACHE — keep ordered after the Binance block."""
        cfg = load_gt_source()
        dexcfg = load_dex_types()
        sleep_s = GT_SLEEP_S if GT_SLEEP_S is not None else cfg["throttle_s"]
        excluded = set(cfg["exclude_dexes"])
        try:
            coins = set(json.loads(Path(settings.BINANCE_WITHDRAW_CACHE).read_text()).get("coins") or [])
        except Exception:
            coins = set()
        llama_pairs = {(c, normalize_symbol(s)): proj for c, s, proj in await self.db.fetch_all(
            "SELECT chain, symbol, project FROM dex_pools_snapshot WHERE source='llama'")}
        rows = []
        gt = self._gt or GeckoTerminalClient()
        async with gt:
            for net_id, chain in cfg["networks"].items():
                for page in range(1, cfg["page_cap"] + 1):
                    try:
                        pools = await gt.fetch_network_pools(net_id, page)
                    except RateLimited:
                        await asyncio.sleep(GT_BACKOFF_S)
                        try:
                            pools = await gt.fetch_network_pools(net_id, page)
                        except Exception:
                            log.warning("[GT] %s: rate-limited twice — network stopped for this tick", net_id)
                            break
                    except Exception as e:
                        log.warning("[GT] %s page %d failed (%s) — network stopped", net_id, page, e)
                        break
                    if not pools:
                        break
                    page_max_vol = 0.0
                    for raw in pools:
                        p = parse_gt_pool(raw, net_id, chain)
                        if p is None:
                            continue
                        page_max_vol = max(page_max_vol, p["volume_1d"] or 0.0)
                        if p["tvl_usd"] < cfg["liq_floor_usd"]:
                            continue
                        if p["project"] in excluded:
                            continue
                        if family_covered(p["project"], cfg["covered_families"]):
                            continue
                        key = (chain, normalize_symbol(p["symbol"]))
                        lp = llama_pairs.get(key)
                        if lp and lp.split("-")[0] == p["project"].split("-")[0]:
                            log.warning("[GT] possible dup vs llama (%s %s: gt=%s llama=%s)"
                                        " — dedup map stale?", chain, p["symbol"], p["project"], lp)
                        rows.append((p["pool_id"], chain, p["project"], p["symbol"],
                                     classify_pool_type(p["project"], None,
                                                        dexcfg["type_by_project"], dexcfg["meta_markers"]),
                                     p["fee_pct"], p["tvl_usd"], p["volume_1d"], None, None,
                                     cex_match(p["symbol"], coins, dexcfg["wrapper_map"]),
                                     "gt", ts))
                    if page_max_vol < cfg["vol_stop_usd"]:
                        break
                    if sleep_s:
                        await asyncio.sleep(sleep_s)
        await self.db.execute("DELETE FROM dex_pools_snapshot WHERE source='gt'")
        if rows:
            await self.db.executemany(
                "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
                " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, source, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
```

(`classify_pool_type` gets `pool_meta=None` ON PURPOSE — GT names are not poolMeta; a token
named "CLOUD" must not classify as CL. `asyncio`, `normalize_symbol` already imported.)
NOTE: with no autouse stub for GT (unlike GasClient), older ingestor tests would hit the
network via `self._gt or GeckoTerminalClient()` — ADD to the conftest autouse fixture the
same no-op pattern used for GasClient:

```python
    class _NoopGT:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def fetch_network_pools(self, network, page): return []
    monkeypatch.setattr("codee.services.pools.ingestor.GeckoTerminalClient", _NoopGT, raising=False)
```

- [ ] **Step 4:** Run ingestor tests + FULL suite — ALL PASS. Commit:

```bash
git add codee/services/pools/ingestor.py codee/tests/test_pools_ingestor.py codee/tests/conftest.py
git commit -m "gt-4: GT ingest step — adaptive pagination, backoff, liq floor, family dedup, audit"
```

---

### Task 5: API — `source` on `DexPool`

**Files:**
- Modify: `codee/services/api/models.py`, `codee/services/api/router.py`
- Test: `codee/tests/test_api.py`

- [ ] **Step 1: failing test** — append to `codee/tests/test_api.py` (reuse the `app`
fixture pattern of `test_dex_pools_endpoint_sorted_by_volume_nulls_last`; note the INSERT
must now include `source`):

```python
async def test_dex_pools_carry_source(app):
    app_, db = app
    await db.executemany(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, source, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [("a", "Base", "uniswap-v3", "WETH-USDC", "CL", 0.05, 9e7, 1e8, 9e8, 114.4, "full", "llama", 1),
         ("gt:solana:M", "Solana", "meteora", "SOL-USDC", "AMM", None, 5e6, 2e8, None, None, "full", "gt", 1)])
    from httpx import AsyncClient, ASGITransport
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        resp = await cli.get("/api/codee/dex/pools")
    rows = {r["pool_id"]: r["source"] for r in resp.json()}
    assert rows == {"a": "llama", "gt:solana:M": "gt"}
```

- [ ] **Step 2:** Run — FAIL (missing field).

- [ ] **Step 3:** `DexPool` gains `source: str = "llama"   # 'llama' | 'gt' (GeckoTerminal gap-fill)`.
Router `dex_pools` SELECT adds `source` after `cex_match`; constructor adds
`source=r[11], updated_at=r[12]` (indices shift — update carefully).

- [ ] **Step 4:** Run test_api + FULL suite — ALL PASS (the pre-existing dex endpoint test
inserts WITHOUT source → default 'llama' applies; only the SELECT index shift could break
it — verify). Commit:

```bash
git add codee/services/api/models.py codee/services/api/router.py codee/tests/test_api.py
git commit -m "gt-5: DexPool.source on the dex endpoint"
```

---

### Task 6: Frontend — ᴳᵀ marker + caveat

**Files (ONLY):** `F:/codefee/Volume_tracker/web/index.html`

⚠ **Working-tree procedure** (maintainer's WIP is in this file): 1) `git diff web/index.html > %TEMP%/both.patch`; 2) `git checkout -- web/index.html`; 3) apply YOUR edits; 4) `git add web/index.html && git commit`; 5) split the saved patch's hunks (the maintainer's mention `sd-pair-icon` or `padding: 5px 28px`) into `%TEMP%/alex.patch` and `git apply %TEMP%/alex.patch` to restore the WIP. (Exact splitter snippet exists in the session history of 11-jun; re-derive: parse hunks by `@@`, keep those whose text matches the two markers.)

- [ ] **Step 1:** In `VIEWS.dex.row`, change the DEX cell:

```js
      row: (d) => `<td>${d.project}${d.source === 'gt' ? ' <span style="color:#848e9c;font-size:9px;vertical-align:super" title="via GeckoTerminal — fee/type may be unknown; volume self-reported by the venue">GT</span>' : ''}</td><td>${d.chain}</td><td>${d.symbol}</td>
```
(rest of the template unchanged).

- [ ] **Step 2:** In `codeeRenderDexGrouped`, mark groups whose pools are GT-sourced — in the
group-build loop add `g.gt = g.gt && d.source === 'gt'` (initialize `gt: true` in the new-group
object), and in the group row template change the first cell to:

```js
        <td>${open ? '▾' : '▸'} ${g.project}${g.gt ? ' <span style="color:#848e9c;font-size:9px;vertical-align:super" title="via GeckoTerminal">GT</span>' : ''}</td>
```

- [ ] **Step 3:** `VIEWS.dex.caveat` — append to the existing string:
`' Smaller venues via GeckoTerminal (ᴳᵀ) — wash-trading possible on memecoin pools; liquidity floor applied.'`

- [ ] **Step 4:** Syntax check (extract the codee IIFE, `node --check`). Commit via the
working-tree procedure above:

```bash
git add web/index.html
git commit -m "gt-6: GT source marker on dex rows/groups + caveat"
```

---

### Task 7: Mirror backend to AAVE_STRAT + both suites

- [ ] **Step 1:** Mirror Tasks 1–5 into `F:/codefee/AAVE_STRAT` (strip `codee.` prefixes; frontend NOT mirrored): `config/gt_source.json`, `config/config.py`, `config/dex_types.json`, `services/dex/classify.py`, `sources/geckoterminal/` (new), `db/migrations/...sql` + `db/sqlite_client.py`, `services/pools/ingestor.py`, `services/api/models.py` + `router.py`, tests `test_config.py`, `test_dex_classify.py`, `test_geckoterminal.py` (new), `test_pools_ingestor.py` (+conftest GT no-op), `test_api.py`. Read each target before editing; never stage `.gitignore`/`web/index.html`/`imagem.md`.
- [ ] **Step 2:** `cd F:/codefee/AAVE_STRAT && PYTHONIOENCODING=utf-8 .venv/Scripts/pytest -q` — ALL PASS (+~12 tests).
- [ ] **Step 3:** Commit mirror: `git commit -m "GeckoTerminal 2nd DEX source (mirror): gap fill + family dedup"`.
- [ ] **Step 4:** Re-run VT suite — green.

---

### Task 8: Merge + deploy + live verify

- [ ] **Step 1:** Merge `codee-gt-source` → VT `main` (stash-dance `web/index.html` around the branch switch) and mirror branch → AAVE_STRAT `master` (stash local edits). Suites green post-merge.
- [ ] **Step 2:** Deploy via `scripts/_deploy.py` (restart included — ingestor + migration changed). The first tick now includes the GT crawl (~10-22min within the 60-min tick).
- [ ] **Step 3: Live verify (port 8000, after the first full tick):**
  - `GET /api/codee/dex/pools?limit=20000` → rows with `source='gt'` present; projects include `meteora*`, `sunswap*`, `pumpswap` (and NOT `near-intents`); ZERO `source='gt'` rows whose project family-matches uniswap/pancake/aerodrome/curve (spot-check Base).
  - SunSwap USDT-WTRX row: fee 0.05 populated (from GT name), liq ≈ $70M order.
  - Audit log: `journalctl | grep "dedup map"` — expect quiet (or investigate).
  - Lending endpoints + llama dex rows unaffected; tick completes < 60min (check two consecutive `last snapshot` ages).
  - Dashboard (hard-refresh): GT rows show the ᴳᵀ marker; grouped view shows meteora/sunswap groups.
- [ ] **Step 4:** Update `docs/codee-backlog.md` (both repos) + memory: GT source DONE + deployed; note the CG-key Phase-2 knob.
