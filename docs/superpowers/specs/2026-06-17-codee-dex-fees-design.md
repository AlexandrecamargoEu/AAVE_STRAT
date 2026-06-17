# Codee — DEX pool fee coverage (fixed + on-chain dynamic)

**Date:** 2026-06-17
**Status:** design, pre-implementation
**Owner:** Alexandre (with Paul as strategist)

## Problem

The DEX radar (`/api/codee/dex/pools`, rendered as a table in the Volume_tracker
"Codee" tab) shows a `FEE` column. For many pools it renders `—` (empty). The
camelot-v3 screenshot (all 15 rows blank) was the trigger, but the gap is broad.

Today `fee_pct` is populated only two ways:

1. **Parsed from a literal `N%`** in the GeckoTerminal pool name (`parse_gt_pool`)
   or the DefiLlama `poolMeta` (`parse_fee_pct`). Only fixed-tier DEXes whose
   feed string carries the tier get filled.
2. **Read-side static fallback** `default_fee_by_project` (router.py) — currently
   6 protocols only.

Everything else is `None → —`.

## Root cause (three distinct buckets)

The blanks are not random. They fall into three groups, each needing a different
source:

| Bucket | Examples | Why blank | Source of truth |
|---|---|---|---|
| **A. Constant-fee AMM** (v2-style, no on-chain getter) | uniswap-v2 forks, sushiswap, pancakeswap-amm, quickswap, raydium-amm | Fee is a hardcoded protocol constant; the pair contract exposes no getter | Protocol docs (public constant) → static map |
| **B. Contract-readable fee** (CL fixed-tier, Algebra dynamic, Curve, solidly) | uniswap-v3, **camelot-v3** (Algebra), pharaoh-v3, curve | Fee lives on-chain (`fee()` / `globalState()`); per-pool or per-block, never one constant | On-chain `eth_call` (per cycle) |
| **C. Non-EVM CL** | orca, cetus, turbos (Solana/Sui) | Tier-based but no EVM `eth_call`; not reachable by our RPCs | Out of scope v1 (stays `—` unless GT name carries it) |

Key insight: bucket A has **no on-chain getter** (so the static map is the *only*
source), while bucket B's fee is per-pool/per-block (so a static constant would be
*wrong* — it must be read live). The two solutions are complementary, no overlap.

## Goal

Fill the `FEE` column for buckets A and B:

- **A:** documented constant per protocol, applied on read (extend existing
  `default_fee_by_project`), flagged `fee_is_default`.
- **B:** the *current* on-chain fee, read each ingest cycle (~60 min, the
  dashboard's existing cadence) and stored in `fee_pct`. For Algebra dynamic-fee
  pools this is a per-cycle snapshot of a value that floats per block — flagged
  `fee_is_dynamic` so the UI can label it (not present a misleading fixed number).

## Non-goals

- **Real-time / per-block fee.** Updates ride the existing ingest cadence. No
  continuous polling, no websockets. Paul confirmed cycle-cadence is acceptable.
- **Non-EVM CL fees** (bucket C). Deferred.
- **No transaction signing.** On-chain reads are `eth_call` only — read-only HTTP
  JSON-RPC, consistent with `sources/gas/client.py` and the sources-layer rule.
- **No VT frontend code in this repo.** This repo delivers data + the API
  contract; the FEE-column render lives in the Volume_tracker codebase.

---

## Part A — Constant-fee AMMs (static map)

**Change:** extend `config/dex_types.json` → `default_fee_by_project` with the
documented swap fee of each single-fee AMM protocol actually present in the feed.
Each entry's value is sourced from that protocol's official docs (a public,
stable constant), not inferred.

**Eligibility rule (strict):** only protocols with a *single* protocol-wide fee
qualify. Explicitly excluded from the static map because their fee is per-pool /
per-class (those go to Part B or stay `—`):
- ve(3,3)/solidly forks with stable-vs-volatile pool classes (aerodrome) —
  a single constant would be wrong;
- StableSwap (curve) — per-pool fee param;
- CL tier DEXes (uniswap-v3) — multiple tiers per protocol.

**Application:** unchanged — router.py already does
`fee_pct = stored if not None else default_fee.get(project)` and sets
`fee_is_default`. Part A is config-only + tests.

**Scoping the list:** pull `SELECT DISTINCT project FROM dex_pools_snapshot
WHERE fee_pct IS NULL` from the production DB to enumerate exactly which
single-fee projects appear, and fill only those (don't invent protocols not in
the feed). Each added entry is annotated with its doc source in the plan.

---

## Part B — Contract-readable fees (on-chain, per cycle)

### B.1 New source module

`sources/onchain/` mirroring `sources/gas/`:

- `client.py` — `OnchainClient`: async-context aiohttp, `_rpc()` (same
  JSON-RPC POST as the gas client), and `fetch_fees(rpcs, calls)` issuing one
  **individual `eth_call` per pool** with bounded concurrency
  (`asyncio.gather` over a chunked list, same pattern the gas client uses across
  chains). Per-pool and per-chain fail-open (a dead RPC / reverted call omits
  that pool). **No Multicall3 in v1** — `aggregate3` would require hand-rolling
  nested dynamic-array ABI encoding with no web3 lib in the repo; with only
  ~tens-to-low-hundreds of bucket-B pools spread across ~10 chains
  (≈5–20 calls/chain), individual calls are simpler, fully testable, and well
  within public-RPC limits. Multicall3 batching is a documented future
  optimization if the pool count grows.
- `parse.py` — **pure** functions (no I/O, testable offline):
  - `fee_calldata(family, abi) -> "0x..."` — the eth_call `data` (4-byte
    selector, no args), read from config per family;
  - `decode_fee(family, abi, return_hex) -> float | None` — slice the return
    word(s), read the fee value (word index per family for tuple returns like
    Algebra `globalState`), apply the per-family denominator → percent; returns
    `None` on empty/`0x`/malformed return.

### B.2 Per-family ABI config

`config/dex_fee_abi.json`:

```jsonc
{
  "families": {
    "univ3":   { "method": "fee()",         "selector": "0xddca3f43", "ret": "uint24", "denom": 1e4 },
    "algebra": { "method": "globalState()", "selector": "0x...",      "ret": "tuple",  "fee_index": 2, "denom": 1e4 },
    "curve":   { "method": "fee()",         "selector": "0xddca3f43", "ret": "uint256","denom": 1e8 }
  },
  "family_by_project": {
    "uniswap-v3": "univ3", "sushiswap-v3": "univ3", "pancakeswap-amm-v3": "univ3",
    "camelot-v3": "algebra", "pharaoh-v3": "algebra", "ramses-hl": "algebra",
    "shadow-exchange-clmm": "algebra", "blackhole-clmm": "algebra"
  },
  "dynamic_families": ["algebra"]
}
```

- A project absent from `family_by_project` is never read (fee stays as-is) — no
  guessing.
- Exact selectors, the Algebra `globalState` field index, and each `denom` are
  **pinned against a captured real eth_call fixture** during TDD (Algebra
  versions differ; never ship an unverified selector/denominator).
- `dynamic_families` drives the read-side `fee_is_dynamic` flag (see B.5).

### B.3 Address resolution

`eth_call` needs the pool **contract address**:

- **GT-sourced rows** (`source='gt'`): address is already in `pool_id`
  (`gt:{network}:{address}`) — parse it.
- **llama-sourced rows** (e.g. camelot): DefiLlama gives only a UUID, no address.
  **Harvest from the GT crawl** — `_refresh_gt_pools` already iterates every GT
  pool per network (including `family_covered` ones it currently skips) and each
  carries `attributes.address`. Record a map
  `{(chain, normalize_symbol(symbol), project): (address, tvl)}` and persist it to
  `data/gt_pool_addrs.json`. On the same (chain, symbol, project) key collision,
  keep the **highest-TVL** address. Project match is the same fuzzy/prefix rule
  `family_covered`/dup-detection already uses (`camelot` ↔ `camelot-v3`).
- **No address resolvable → fee stays `—`** (fail-open; acceptable per Paul).

### B.4 Ingestor integration

New method `_enrich_dex_fees(ts)`, called in `run_once` **after**
`_refresh_gt_pools` (so both the llama snapshot and the GT address harvest exist),
guarded/non-fatal like every other DEX step:

1. Read candidate rows: `SELECT pool_id, chain, project, symbol FROM
   dex_pools_snapshot WHERE project IN (family_by_project keys)`.
2. Resolve each address (B.3); drop unresolved.
3. Group by chain; for each chain with a configured RPC, issue one `eth_call`
   per pool, bounded by `asyncio.gather` over chunks (e.g. ≤20 concurrent) to
   stay polite to public RPCs.
4. Decode → percent; `UPDATE dex_pools_snapshot SET fee_pct=? WHERE pool_id=?`
   for successful reads only. A reverted/empty call leaves that pool's prior
   value untouched (last-known-good).

RPC URLs come from `config/gas.json` `rpcs` (already covers the EVM chains where
bucket-B DEXes live). Chains without a configured RPC are skipped.

### B.5 Storage & precedence

- On-chain fee is **stored** in `fee_pct` (it is per-pool, cannot be a read-side
  constant). No schema change — reuse the existing column.
- Read precedence (already in router.py): stored `fee_pct` (on-chain or
  name-parsed) wins; else `default_fee_by_project`; else `None → —`.
- `fee_is_dynamic` is **derived on read** in router.py:
  `project in dex_fee_abi.dynamic_families`. No new column.

---

## API contract change

`DexPool` (services/api/models.py) gains one field:

```python
fee_is_dynamic: bool = False  # fee is adaptive/per-block (Algebra); the value is a per-cycle snapshot
```

router.py sets it from the `dynamic_families` config. `fee_is_default` (static
map) and `fee_is_dynamic` (on-chain variable) are mutually exclusive in practice.
The VT frontend (separate repo) uses the flag to render e.g. `~0.05%` or a
`dyn` badge instead of a bare number. **Frontend change is a downstream follow-up
noted here, not implemented in this repo.**

## Failure handling (fail-open everywhere)

- `_enrich_dex_fees` wrapped in try/except in `run_once`; any failure logs and
  leaves the snapshot from the prior step intact (never breaks the lending tick).
- Per-chain RPC failure → that chain's pools keep their prior fee.
- Per-pool decode failure / `allowFailure` miss → that pool keeps its prior fee.
- Unresolved address → `—`.
- No fabricated value is ever written.

## Testing (TDD, offline fixtures)

- `sources/onchain/parse.py` is pure → unit-tested with **captured real**
  `eth_call` return hex for: a UniV3 pool (known tier, e.g. 0.05%), an Algebra
  pool (camelot-v3), and an empty/`0x` (reverted) return. Asserts exact percent
  output — this pins selectors, the Algebra word index, and denominators.
- Address harvest: fixture GT pool payloads → assert the
  `{(chain,sym,project): address}` map and the highest-TVL tiebreak.
- Static map (Part A): assert documented constants and that read-side
  application sets `fee_is_default`.
- `fee_is_dynamic` derivation: assert true for Algebra projects, false otherwise.
- Golden/API tests updated if the DexPool shape change affects a locked payload.

## Config / files touched

- `config/dex_types.json` — extend `default_fee_by_project` (Part A).
- `config/dex_fee_abi.json` — **new** (Part B families + project map).
- `sources/onchain/{__init__,client,parse}.py` — **new** (Part B).
- `services/pools/ingestor.py` — address harvest in `_refresh_gt_pools`;
  new `_enrich_dex_fees`; call in `run_once`.
- `services/api/models.py` — `DexPool.fee_is_dynamic`.
- `services/api/router.py` — set `fee_is_dynamic` on read.
- `tests/` — new tests per above.
- `data/gt_pool_addrs.json` — new runtime cache (gitignored).

## Scope boundaries

- Bucket C (non-EVM CL) deferred — clearly stays `—`.
- v2-style AMMs rely on Part A; if a v2 fork isn't a single-fee protocol it is
  not added (no wrong constants).
- Concurrency chunk size and per-chain RPC coverage are the practical limits; pools
  on chains without a configured RPC stay `—` until the RPC is added to gas.json.
