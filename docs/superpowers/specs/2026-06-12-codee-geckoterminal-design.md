# Codee — GeckoTerminal as 2nd DEX source (gap fill + dedup)

**Date:** 2026-06-12
**Status:** design — pending spec review
**Origin:** Paul (11-jun): CoinGecko's DEX list shows venues DefiLlama misses; confirmed by
cross-reference — ~7% of CG top-100 volume (~$350-390M/day) is LP DEXes with ZERO pools in
DefiLlama's yields feed (Meteora ~$145M, Humidifi, SunSwap/Tron, PumpSwap, Rhea/NEAR,
Hydrex…), concentrated on Solana + exotic chains. Paul's hard requirement: *"cross reference
them with the ones we already have so we don't double list any."* Scope agreed with
Alexandre: adaptive top-pools-per-network (not a manual DEX list), all validated by a live
PoC (`scripts/poc_geckoterminal.py`, 12-jun).

---

## Goal & scope

Add GeckoTerminal (CoinGecko's on-chain API) as a SECONDARY source for `dex_pools_snapshot`,
contributing ONLY pools from DEXes DefiLlama's yields feed doesn't cover. DefiLlama stays
primary (better fee/type derivation). No UI restructuring — GT rows appear in the existing
DEX Pools tab with a source marker.

### Confirmed decisions (locked with Alexandre, 12-jun)

- **Dedup level: by DEX family, with audit** (option C). GT dex-ids are chain-suffixed
  (`uniswap-v3-base`, `aerodrome-slipstream-3`, `curve-base`) — PoC measured ~100 escaped
  dupes on Base with exact-id matching. Therefore: **prefix-with-boundary family matching**
  (`uniswap`, `aerodrome`, `curve`, … followed by `-`, digit suffix or end) against a config
  list of covered families. Unknown new dex (e.g. `hydrex-integral`) matches nothing → kept
  (it IS the gap being filled). Plus a per-tick audit: identical (chain, normalized pair)
  present from both sources with similar dex names → WARN "dedup map may be stale" (log
  only, never blocks).
- **Non-LP venue blocklist**: `near-intents` (121 synthetic intent-settlement "pools" in the
  PoC) and the like are not LP DEXes — explicit `exclude` list next to the dedup config.
- **Scope: adaptive top-pools-per-network** (not fixed pages, not a DEX list): per network,
  paginate `/networks/{id}/pools` (sorted by 24h volume desc) until EITHER a whole page has
  h24 volume < $10k (sort-aligned early-stop; the tail below is dead) OR a hard cap of 25
  pages. ~15 networks from config (gap chains + the majors we track). Self-maintaining:
  any new relevant DEX on any tracked chain appears automatically.
- **Row quality filter: liquidity (`reserve_in_usd`) ≥ $10k**, NOT volume — volume is
  fakeable (PoC: SPCX/SOL "$100M volume" on $0.0005 liquidity), liquidity isn't. Same floor
  as the rest of the table.
- **Rate limit (measured, not documented): stricter than the nominal 30/min** — 429s at
  24/min in the PoC. Production: throttle ≥3.5s between calls (~17/min) + on 429 back off
  65s and retry once; second 429 → stop that network for the tick (fail-open, keep what we
  got). Worst case ~375 calls ≈ 22min inside the 60-min tick.
- **Fee bonus:** GT pool `name` carries the fee tier on CL DEXes ("WETH / USDC 0.05%") —
  reuse the existing `parse_fee_pct` on the name; "—" otherwise.

**Out of scope (YAGNI):** GT as a price/orderbook source; trust-score ingestion; replacing
DefiLlama rows with GT data; per-pool address-level reconciliation (UUID vs address makes it
heuristic — family-level satisfies Paul's requirement with zero double-list risk).

---

## PoC findings (live, 12-jun — the design constraints came from here)

- Mechanics validated on 5 networks / 28 calls: Solana kept 81 (pumpswap 62, meteora 17,
  humidifi 2 — the exact gap), junked 71 wash pools, deduped 8; Tron caught SunSwap v3
  USDT/WTRX $60M vol / $73M liq (the pool Paul saw on CG); NEAR caught rhea (35).
- GT network ids differ from chain names (`sui-network`, not `sui`) → config table
  `gt_networks` maps GT id → our chain display name.
- Chain-suffixed dex ids → family dedup (above). Base run: 116 "kept" of which ~102 were
  uniswap/pancake/aerodrome/curve chain-variants — exact-id dedup is NOT viable.
- `near-intents` pollution → exclude list (above).

## Components

### 1. Config — `config/gt_source.json`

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

(Exact GT network ids verified against `/api/v2/networks` during implementation — the PoC
confirmed `sui` is wrong; any id that 404s is skipped with a warning, fail-open.)

Family match rule: dex_id matches family F iff `dex_id == F` or `dex_id.startswith(F + "-")`
or `dex_id` matches `F` followed by a version/chain suffix pattern (`re.fullmatch(F +
r"([-_].*)?")`). Pure helper, unit-tested against the PoC's observed ids (uniswap-v4-base →
covered; hydrex-integral → not; aerodrome-slipstream-3 → covered; meteora-damm-v2 → not).

### 2. Source — `sources/geckoterminal/client.py` (HTTP-only, pattern of gas/binance)

`GeckoTerminalClient` (async ctx manager, aiohttp, DEFAULT_TIMEOUT 30s):
- `fetch_network_pools(net_id, page) -> list[dict]` — GET
  `/api/v2/networks/{net}/pools?page={n}`; raises on HTTP error (caller handles).
- The ingest-side iterator implements: throttle (asyncio.sleep `throttle_s` between calls),
  429 → sleep 65s, retry once, second 429 or any other error → stop THAT network, keep
  partial (fail-open), `log.warning`.

Pure parser `sources/geckoterminal/parse.py`:
```python
parse_gt_pool(raw: dict, chain: str) -> dict | None
# extracts: pool address (id), dex_id, name -> symbol "A-B" (split " / ", strip fee token),
# fee_pct via existing parse_fee_pct(name), reserve_usd, vol h24/... -> volume_1d;
# volume_7d = None (GT page payload has no 7d) ; apy_base = None (GT has no fee APY)
# returns None on malformed entries (fail-open)
```
Symbol normalization: GT name "WETH / USDC 0.05%" → symbol "WETH-USDC" (matches the table's
pair convention; the existing cex_match/wrapper fold applies unchanged).

### 3. Ingest step (extends `_refresh_dex_snapshot` flow in the ingestor)

New guarded block AFTER the DefiLlama dex snapshot write (so the audit sees final llama
rows): `_refresh_gt_pools(ts)`:
1. For each configured network: adaptive pagination (early-stop/cap/throttle/backoff).
2. Per pool: parse → liquidity floor → exclude list → family dedup vs `covered_families`.
3. Classify: `pool_type` via existing `classify_pool_type(dex_id, name, ...)` — GT dex ids
   go through the same slug map. `dex_types.json` gains the known gap DEXes:
   `meteora-dlmm="LB"` (bin model), `meteora-damm-v2="AMM"`, `meteora="AMM"`,
   `pumpswap="AMM"`, `sunswap-v3="CL"`, `sunswap-v2="AMM"`, `rhea-finance="AMM"`;
   humidifi and anything else unknown stay `"?"` (never guessed).
4. `cex_match` via the existing helper + Binance coins cache.
5. INSERT into `dex_pools_snapshot` with `source='gt'` (pool_id = GT address, prefixed
   `gt:{network}:{address}` to avoid any collision with DefiLlama UUIDs).
6. Audit: for each inserted GT row, if a `source='llama'` row exists with same (chain,
   normalized symbol) and `dex_id` family-matches that row's project → `log.warning`
   ("possible dup — dedup map stale?"). Log only.

Replace semantics: the GT DELETE covers only `WHERE source='gt'` rows (llama rows are
replaced by the existing step). GT failure mid-tick → partial GT data for this tick is
acceptable (radar rows, not accounting).

### 4. Schema (migration)

`ALTER TABLE`-free approach: SQLite supports ADD COLUMN —
`ALTER TABLE dex_pools_snapshot ADD COLUMN source TEXT NOT NULL DEFAULT 'llama'`.
Migration file gains the ALTER guarded by a pragma check (the migrations file is an
idempotent executescript — use `CREATE TABLE IF NOT EXISTS` pattern; for the new column,
recreate-table-if-missing-column is overkill: simplest idempotent route is a try/except
ALTER in `apply_migrations` — implementation detail for the plan; requirement: existing
DBs upgrade in place, fresh DBs get the column in the CREATE).

### 5. API + UI

- `DexPool` gains `source: str = 'llama'`. Endpoint unchanged otherwise.
- UI: GT rows get a small muted `ᴳᵀ` marker after the DEX name (tooltip "via GeckoTerminal
  — fee/type may be unknown; volumes self-reported by the venue"). Grouped view: groups are
  by project as today (GT dex ids are distinct projects, so groups appear naturally);
  group aggregates unchanged.
- Caveat line of the dex tab gains: "smaller venues via GeckoTerminal — wash-trading
  possible on memecoin pools; liquidity floor applied."

## Testing (TDD, offline fixtures)

- Family-match helper: the four PoC anchors (uniswap-v4-base covered, aerodrome-slipstream-3
  covered, hydrex-integral kept, meteora-damm-v2 kept) + boundary cases (curve vs curvex →
  curvex kept).
- Parser: GT fixture (captured PoC payload shape): name→symbol+fee, reserve/volume mapping,
  malformed → None.
- Ingest: stub GT client — early-stop on all-below-vol page; 429→backoff→retry→stop-network
  partial keep; liquidity floor; exclude list; family dedup; source='gt' rows written;
  llama rows untouched; GT failure leaves llama snapshot intact; audit warning fires on a
  planted dup.
- API: source field present; mixed-source ordering stays volume-desc.
- Migration: existing DB (fixture without column) upgrades; fresh DB has it.
- Golden untouched.

## Deploy

Backend + ingestor + migration → restart. Mirror backend+tests to AAVE_STRAT. Live verify:
`source='gt'` rows present (meteora/sunswap/pumpswap families), counts sane, zero family
dupes on a spot-check (Base: no uniswap-* rows with source='gt'), audit log quiet, lending
+ llama dex rows unaffected, tick duration still < 60min (GT adds ≤ ~22min worst case).

## Phase-2 knobs (deferred)

CoinGecko API key for higher rate limits; GT trust/liquidity scores; 7d volume via a second
GT endpoint; DEX-vs-CEX price spread (GT carries live prices — natural next step for Guto).
