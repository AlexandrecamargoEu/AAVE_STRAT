# Codee — DEX Pools radar (dex↔cex strategy overview)

**Date:** 2026-06-11
**Status:** design — pending spec review
**Origin:** Paul (11-jun): *"DEX name / Dex pool over 100k / trading fee / pairs — do you think
we could get a different dashboard with this info pulling from DefiLlama? We're gonna do more
dex↔cex strategies but we need an overview of what's available atm to choose from. This would
take priority over any new lending-looping features. We're looking to put Guto on a revenue
generating strategy soon."* Plus: *"There are also different types of pools. CL, AMM, etc."*
The deposit-capacity feature (spec/plan 2026-06-11) is parked behind this.

---

## Goal & scope

A new **DEX Pools** view: every meaningful DEX pair pool across chains with DEX name, chain,
pair, pool type (CL/AMM/…), trading fee, TVL, 1d/7d volume, fee APY, and a per-pair
**CEX-pairability flag** (are the pair's legs tradable on Binance?) — so Paul/Guto can scan
what exists and pick dex↔cex targets. Read-only radar; no execution, no price comparison (yet).

### Confirmed decisions (locked with Alexandre, 11-jun)

- **CEX-pairability is a FLAG + toggle, not a hard filter** (overview first, actionable cut
  one click away — house "mark, don't hide" rule). Per-leg match against the full Binance
  coin list; states `full | partial | none | ?` (? = no Binance data).
- **Dedicated table `dex_pools_snapshot`**, written by a new step in the SAME 60-min ingest
  tick — the DefiLlama `/pools` response is ALREADY fetched every tick; the DEX cut is a
  second pass over it (zero extra network). Lending pipeline untouched. Replace-per-tick
  (no history in v1; table leaves the door open).
- **Permissive ingest floor (TVL ≥ $10k) + UI opens filtered at $100k** via the existing
  liquidity slider (same pattern/decision as the lending dust-floor).
- **UI: new sub-tab "DEX Pools" inside the Codee section** (option C: promote to its own
  sidebar section later if it becomes Guto's daily tool).
- **Fees: only real per-pool data** (from `poolMeta`); protocols with variable/dynamic fees
  (curve, camelot, fluid, joe) render "—" — a protocol-level "typical fee" would be a guess.
  On-chain exact fee reads are Phase-2.

**Out of scope (YAGNI, noted for later):** volume/TVL history + 30d averages; DEX-vs-CEX
price spread per pair (natural step 2 for Guto); ±2% depth; pool-type dropdown filter;
IL modeling; execution.

---

## Source facts (probed live, 11-jun)

DefiLlama `/pools` (already ingested per tick) carries per DEX pool: `project`, `chain`,
`symbol` ("WETH-USDC"), `tvlUsd`, `volumeUsd1d`, `volumeUsd7d`, `apyBase` (fee APY),
`apyReward`, `poolMeta`, `underlyingTokens`, `stablecoin`, `ilRisk`. Protocol category comes
from the existing `protocol_categories.json` cache (T2 feature) — DEXes have category
`Dexes`-family values.

- **Pool type is NOT a first-class field but is reliably derivable:** DefiLlama splits
  protocols per version (uniswap-v3 = CL, uniswap-v2 = AMM, curve-dex = StableSwap…), and
  `poolMeta` disambiguates mixed protocols per pool (Raydium: "Concentrated" vs "Standard").
  Measured: top-25 DEXes by volume (≈99% of $100k+ pool volume) all classify cleanly.
- **Fee tier lives in `poolMeta`** on the volume-dominant CL DEXes (uniswap v3/v4 "0.3%",
  pancake v3, sushi v3, cetus, ramses/pharaoh/shadow "CL 0.05%", alien-base). Only
  unambiguous `X%` patterns are parsed; aerodrome's "CL1 - 0.00" format is tick-spacing-like,
  NOT clearly a fee → "—". Absent on curve/orca/fluid/camelot/joe → "—".
- **Binance coin list:** the signed capital/config fetch (already per tick) returns ~871
  coins; today only the 4 capital classes are cached. The full symbol list will be cached
  additively for CEX matching.

## Components

### 1. Pure classification — new `services/dex/classify.py` (analyzer-twin: no I/O)

```python
classify_pool_type(project: str, pool_meta: str | None, type_map: dict) -> str
# 'CL' | 'AMM' | 'StableSwap' | 'Weighted' | 'LB' | '?'
# precedence: poolMeta markers (e.g. "Concentrated"/"Standard", "CL ...") > slug map > '?'

parse_fee_pct(pool_meta: str | None) -> float | None
# Only unambiguous percent patterns: "0.3%" -> 0.3 ; "CL 0.05%" -> 0.05 ;
# anything else (incl. aerodrome's "CL1 - 0.00" tick-spacing format, junk, None) -> None

cex_match(symbol: str, binance_coins: set[str], wrapper_map: dict) -> str
# 'full' | 'partial' | 'none' | '?'(empty coin set)
# split pair on '-', fold each leg: normalize_symbol -> wrapper_map (WETH->ETH, WBTC->BTC,
# USDbC->USDC, BTCB->BTC, ...) -> membership in binance_coins. 3+-token symbols (rare
# tri-pools): full only if ALL legs match, partial if any.
```

Config `config/dex_types.json`:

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

(Wrapper folding is heuristic by design — wstETH≈ETH ignores the staking premium; fine for
a pairability FLAG, would not be fine for pricing. Unknown legs simply don't match → partial/none.)

### 2. Ingestion (new step in `PoolsIngestor.run_once`, fail-open)

After the lending snapshot, a guarded block (`try/except` like the gas/binance blocks —
a DEX-cut failure never hurts the lending tick):
- Filter the already-fetched supply list: project category ∈ `dex_categories` (from the
  categories cache; **empty/missing cache → skip the DEX step this tick, keep previous
  table** — fail-open) + `'-' in symbol` + `tvlUsd ≥ 10_000`.
- Classify type/fee/cex per pool (binance coins from the extended withdraw cache).
- Write `dex_pools_snapshot`: DELETE all + INSERT batch, one transaction per tick.

Binance cache extension: `binance_withdraw.json` gains additive key
`"coins": ["BTC","ETH",...]` (all coin symbols from capital/config). Empty when keyless →
`cex_match='?'` for all (never guessed).

DB migration (new file in `db/`): 

```sql
CREATE TABLE IF NOT EXISTS dex_pools_snapshot (
  pool_id TEXT PRIMARY KEY, chain TEXT NOT NULL, project TEXT NOT NULL,
  symbol TEXT NOT NULL, pool_type TEXT NOT NULL, fee_pct REAL,
  tvl_usd REAL NOT NULL, volume_1d REAL, volume_7d REAL,
  apy_base REAL, cex_match TEXT NOT NULL, updated_at INTEGER NOT NULL
);
```

### 3. API

`GET /api/codee/dex/pools?limit=500` (le=2000) → list ordered by `volume_1d DESC NULLS LAST`,
shape `DexPool(pool_id, chain, project, symbol, pool_type, fee_pct, tvl_usd, volume_1d,
volume_7d, apy_base, cex_match, updated_at)`. No server-side filters in v1 (client filters,
consistent with the other tabs).

### 4. UI (VT `web/index.html`, Codee section)

- New sub-tab button **DEX Pools** + `VIEWS.dex` entry:
  cols `DEX | Chain | Pair | Type | Fee | TVL | Vol 1d | Vol 7d | Fee APY | CEX`,
  `liq` accessor → `tvl_usd` (existing slider, default $100k), `asset` accessor → `symbol`
  (existing pair search). Fee renders `0.05%` or "—"; CEX renders `✓`(full) `◐`(partial,
  title="one leg not on Binance") `✗`(none) `?`(no Binance data).
- New toggle **"CEX-pairable only"** (shows only `full`; pattern of the withdrawable toggle;
  no-op on other views).
- Caveat line: "Fee APY = trading fees (DefiLlama, self-reported adapters); IL not modeled;
  type/fee derived — '?'/'—' = unknown, never guessed."
- Lending-specific filters (capital anchor, max hops, non-lending toggle) are no-ops on this
  view, as they already are cross-view.

## Testing (TDD, offline fixtures)

- `tests/test_dex_classify.py` (pure): slug map (uniswap-v3→CL, curve→StableSwap),
  poolMeta precedence (raydium Concentrated→CL beats slug AMM), unknown→`?`;
  fee parse ("0.3%"→0.3, "CL 0.05%"→0.05, None/junk→None);
  cex_match: full (WETH-USDC w/ ETH+USDC listed via wrapper fold), partial, none,
  empty coin set→`?`, tri-pool rule.
- Ingestor: tick writes the table from a stub payload; replace semantics (second tick
  removes vanished pools); missing categories cache → step skipped, previous table kept;
  DEX-step exception doesn't fail the lending tick; `coins` key cached from capital/config.
- API: shape + volume ordering + nulls last.
- Golden untouched (lending paths unchanged).

## Deploy

Backend + ingestor + migration → restart required. Mirror backend+tests to AAVE_STRAT
(frontend VT-only). Live verify: table populated (thousands of rows), top rows are the
majors (uniswap-v3 WETH-USDC etc.), fee column populated on uni-style DEXes, CEX flags
sane (WETH-USDC=full, exotic farm token=none/partial), toggle works, lending tabs intact.

## Phase-2 knobs (deferred)

History + 30d volume averages; DEX-vs-CEX price spread per pair (step 2 for Guto's strategy);
±2% depth; type filter dropdown; on-chain exact fees for "—" protocols; promote to own
sidebar section.
