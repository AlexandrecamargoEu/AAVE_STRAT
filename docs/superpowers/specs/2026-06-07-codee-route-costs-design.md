# Codee — Route execution costs + dynamic viability (min capital / payback)

**Date:** 2026-06-07
**Status:** design — pending spec review
**Origin:** Alexandre: *"não adianta ver bons spreads na UI sem considerar o custo real para
entrar"* — routes show gross spreads; the one-time USD cost of executing every leg (gas +
Binance bridge fees) is never measured nor surfaced, so route viability is unknowable from the
dashboard.

---

## Goal & scope

Compute the **real one-time USD cost of executing a route** (every leg: supply, borrow,
bridge, plus the mirrored exit/unwind), surface it per route with a per-leg breakdown, and
derive **dynamic viability** numbers — minimum executable capital, payback days, APY drag —
in an expandable full-width panel per route. **Nothing static: no magic N-days, no hardcoded
capital.** Both anchors are derived from route data; the user can edit capital and everything
recalculates client-side.

### Confirmed decisions (locked with Alexandre, 06–07 jun)

- **No capital input required to rank** — the API ships facts in USD (`cost_*`,
  `min_capital_usd`); all capital arithmetic is client-side JS. Ranking stays by gross
  spread/net_apy (cost columns inform, they don't reorder — Phase-2 knob).
- **Min capital = smallest capital that can physically execute the route**, driven by
  Binance `withdrawMin` per (coin, network) at each bridge leg, scaled by the fraction of
  initial capital that leg moves (LTV product). NOT a profitability threshold — at the
  executable minimum the payback is usually terrible, and that contrast IS the information.
- **Payback is derived, never configured**: `payback_days = cost_cycle × 365 / (capital ×
  spread)`. Prefill capital = `min_capital_usd`; user edits → payback/drag/net-APY recalc on
  keystroke.
- **Full cycle cost** = entry + mirrored exit (repay + withdraw each hop in reverse + bridge
  back). Capturing a spread requires getting out; entry-only cost understates ~2×.
- **UI: full-width expandable panel** (Binance mega-menu style, VT-native dark CSS), opened
  by clicking the route row — NOT extra table columns. Table gains at most one discreet
  `cost cycle $` column. One panel open at a time. Capital field lives inside the panel,
  per-route.
- **Scope order:** Multi-Hop tab first (where cost decides); then the same fields on
  passive/cross-chain rows (cost there is a single entry+exit, trivial reuse).
- **Slippage is out of scope** — routes never swap (borrow B → bridge B → supply B; Binance
  converts nothing). Stable↔stable at par by construction.

**Out of scope (YAGNI):** DEX slippage; non-Binance bridges (LiFi/Socket quotes); per-protocol
gas-units table (validated unnecessary — see findings); ranking reorder by net-after-cost;
health-factor / liquidation cost modeling; execution.

---

## Validation findings (live tests, 06–07 jun 2026 — `scripts/poc_route_costs.py`)

Every data source was probed live before this design was locked:

1. **Empirical gas (receipts of real Aave V3 txs, 4 chains).** Sampled recent `Supply`/
   `Borrow` events via `eth_getLogs` + receipts:
   - supply ≈ **148k–194k gasUsed**, borrow ≈ **256k–360k** — remarkably consistent across
     Ethereum/Base/Arbitrum/BSC → flat per-operation gas units are accurate; a per-protocol
     table is over-engineering (error measured in cents).
   - Real USD: Base $0.003/supply, Arbitrum $0.005, BSC $0.005, Ethereum $0.02–0.27.
2. **Ethereum gas reputation is stale — verified on-chain.** Historical `baseFeePerGas`
   from block headers: 46 gwei (2021-08) → 15–18 gwei (2022→2024-10) → **0.61 gwei
   (2025-03)** → **0.06–0.15 gwei (2026-06)**. ~300× collapse (blobs/EIP-4844 + L2 migration
   + gas-limit raises + ETH at ~$1.57k). 24h `eth_feeHistory` (8 200 blocks): median 0.155,
   p95 0.38, max 1.4 gwei. Still the most volatile chain → use **p75 of recent feeHistory**
   for Ethereum instead of spot `eth_gasPrice`; a regime flip auto-propagates via the live
   fetch (same philosophy as the `reward_active_pools` regime signal).
3. **Cost hierarchy is inverted vs intuition: gas is noise, Binance `withdrawFee`
   dominates** (10–100× the gas of a leg). Precision effort goes to the fee, not gas.
4. **Binance fees+mins are free to obtain.** The signed `capital/config/getall` we already
   fetch every tick carries `withdrawFee` + `withdrawMin` per network — currently parsed
   only for enable flags and discarded. Additionally a **public, unsigned endpoint**
   (`www.binance.com/bapi/capital/v1/public/capital/getNetworkCoinAll`, 871 coins) returns
   the same fields — verified live; serves as keyless fallback (it is unofficial: fallback
   only, signed endpoint stays primary). Live fees today: USDT→BSC $0.01, →Arbitrum $0.10,
   →ETH $0.40; USDC→Base $0.20, →ETH $0.50. `withdrawMin`: 5 for USDT/USDC, 0.002 ETH.
5. **Current static numbers in `chains.json` are 5–50× wrong** (`gas_per_tx: $1.20` for
   Ethereum vs real $0.02–0.27; `bridge_cost_usd: $1.00` vs real $0.40). `gas_per_tx` is
   dead config (consumed nowhere); multi-hop's `bridge_cost_usd` sums guessed numbers and
   is displayed but never deducted. This feature replaces both.
6. **Public RPCs work but need fallbacks**: 10/11 chains answered `eth_gasPrice` free;
   llamarpc/ankr/cloudflare failed intermittently, publicnode/drpc agreed to 4 decimals →
   ≥2 RPC URLs per chain + last-known-good cache.
7. **DefiLlama native prices OK** (`coins.llama.fi`), one fix: MATIC id is now
   `polygon-ecosystem-token` (POL).

### Alternatives considered for cost extraction

- **[✓] Hybrid 3-layer** — Binance `withdrawFee`/`withdrawMin` live (dominant, exact) + flat
  gas units × live per-chain gas price × native price (validated ±cents) + static flat for
  non-EVM/RPC-down. *Why:* matches measured cost structure; every layer validated live.
- **Static config (status quo)** — measured 5–50× wrong, goes stale silently. Rejected.
- **`eth_estimateGas` per route** — needs funded wallet state per protocol. Infeasible.
- **Receipt sampling in the ingestor** — most accurate but fragile (`eth_getLogs` limits
  differ per RPC; it was the flakiest part of the PoC) and needs per-protocol addresses/
  topics. Kept as a one-off calibration tool (`scripts/poc_route_costs.py`), not a tick job.
- **Third-party gas APIs** (Etherscan oracle, Owlracle…) — keys, rate limits, fewer chains.
- **Bridge aggregators (LiFi/Socket)** — the project's canonical bridge is Binance by
  decision; their quotes price a different route.

---

## Cost model (formulas)

Per-tx gas cost: `gas_units × gas_price_chain × native_price_usd`.

Gas units (flat, empirically validated): approve **55k**, supply **160k**, borrow **300k**,
ERC-20 transfer **65k**. Non-EVM chains (Solana/Sui/Tron): flat `gas_per_tx` USD from
`chains.json` (refreshed values).

**Entry legs** of a multi-hop path (per hop on (chain, project)):
- supply leg: approve + supply (2 txs on hop chain)
- borrow leg (every non-terminal hop): borrow (1 tx)
- transition same-chain edge: $0 extra (next hop's approve+supply already counted)
- transition cross-chain: ERC-20 transfer to Binance deposit address (1 tx, source chain)
  + `withdrawFee(coin, dest_network) × coin_price_usd`

**Exit (unwind, mirrored, reverse order):** per hop: repay (approve + repay ≈ borrow-class
cost) + withdraw (≈ supply-class cost); each cross-chain transition bridges back (transfer +
withdrawFee toward the origin chain). `cost_exit_usd` computed leg-by-leg the same way —
no "×2 heuristic".

`cost_cycle_usd = cost_entry_usd + cost_exit_usd`.

**Min executable capital.** The fraction of initial capital moved at bridge leg *k* is the
LTV product the analyzer already propagates (`S` in `enumerate_multihop_paths`):

```
min_capital_usd = max over bridge legs k ( withdrawMin_usd(coin_k, dest_k) / fraction_k )
```

Pure same-chain routes still pay the ENTRY bridge (capital lives on Binance), so
their floor is the entry class's `withdrawMin` — never 0. Only transitions add
further bridge legs.

**Client-side viability (browser, on keystroke; never on the server):**

```
payback_days = cost_cycle_usd × 365 / (capital × spread)
apy_drag_pct = cost_cycle_usd / capital × 100     # one full cycle amortized over 1 year —
net_apy_pct  = spread − apy_drag_pct              # parameter-free; payback carries the
                                                  # real time axis
```

Displayed primitives: payback days, drag, net APY — all at the current capital. Spread used
is the route's ranking metric (`net_apy` for multi-hop, `spread` elsewhere). No horizon
input anywhere: drag assumes one cycle/year (conservative lower bound on net), and payback
tells the user how fast the cost is actually recovered.

---

## Architecture (respects all CLAUDE.md design rules)

```
INGESTION (per 60-min tick)        PURE                       API / WEB
sources/binance/withdraw.py        services/routes/costs.py   router.py: cost fields
  + build_withdraw_fees()            route_cost(path, tables)   on MultiHopRoute (then
  + build_withdraw_mins()            -> CostBreakdown           passive/crosschain)
sources/gas/client.py  (NEW)         min_capital(path, mins)  web: expandable panel
  eth_gasPrice / feeHistory(p75,ETH)  NO I/O, NO state          (VT-native CSS)
  2 fallback RPCs per chain
ingestor.py caches:
  data/binance_withdraw.json (extended: fees+mins)
  data/gas_prices.json (NEW: per-chain usd_per_tx inputs + fetched_at)
```

- **`services/routes/costs.py` is 100% pure** (analyzer.py twin): input = path nodes/borrow
  legs/fractions + cost tables (gas usd-per-unit per chain, fees, mins, native prices);
  output = `CostBreakdown` dataclass (entry legs[], exit legs[], totals, min_capital,
  stale flag). Offline-testable with fixtures.
- **Sources stay HTTP-only**; the gas client is JSON-RPC over HTTP (no signing, no wallet).
- **Fail-open everywhere**: any source failing → last-known-good cached value + route-level
  `cost_stale: true` (UI badge ⚠). Never hide a route over missing cost data (quality-flag
  philosophy). Missing chain RPC AND no cache → fall back to `chains.json` flat + stale flag.
- `chains.json`: `gas_per_tx` values refreshed (they become the non-EVM/last-resort layer);
  `bridge_cost_usd` becomes dead → removed from multi-hop math in favor of real fees
  (kept in file until the UI no longer reads `bridge_cost_usd`, then dropped).

### API additions (additive, no breaking shape changes)

On `MultiHopRoute` (and later `PassiveRoute`/`CrossChainRoute`):

```
cost_entry_usd: float | None      # None = cost unknown (no data at all) — show "—", never hide
cost_exit_usd:  float | None
cost_cycle_usd: float | None
cost_stale: bool                  # any component from last-known-good
min_capital_usd: float | None
cost_breakdown: [ { leg: str, kind: "supply|borrow|bridge|transfer|repay|withdraw",
                    chain: str, detail: str, usd: float } ]
```

### UI (web/index.html — VT-native styling, NOT the old amber look)

- Multi-Hop table: one new discreet column `cost cycle $`. Row click toggles a **full-width
  expandable panel** under the row (accordion, one open at a time, pushes rows down).
- Panel layout (two blocks side by side):
  - **left — EXECUTION COST:** per-leg breakdown (entry legs, then exit summary), totals
    ENTRY / EXIT / FULL CYCLE.
  - **right — VIABILITY:** `Capital mínimo: $X` · editable `Capital [$ ...]` input
    (prefill = min capital) · `Payback: N days` · `Drag: −x%` · `Net APY: y%` — all recomputed
    on keystroke, pure JS, zero API calls.
- ⚠ badge on payback when poor at current capital; `cost_stale` badge when cached data in use.

---

## Testing (TDD, all offline, fixtures)

- **Fixture**: captured Binance capital/config payload WITH `withdrawFee`/`withdrawMin`
  (extend the existing T3 fixture) + a gas-prices fixture + native-prices fixture.
- `tests/test_binance_withdraw.py`: `build_withdraw_fees` / `build_withdraw_mins` parsing —
  fee in coin units → USD via price; disabled networks skipped; unmapped network codes skipped.
- `tests/test_route_costs.py` (pure `costs.py`):
  - single-hop passive: entry = approve+supply; exit = withdraw; no bridge terms.
  - 3-hop with one cross-chain + one same-chain edge: bridge fee applied once, edge $0,
    transfer gas on source chain, exit mirrors with bridge back.
  - min capital: dominated by the deepest bridge leg when fractions shrink
    (e.g. withdrawMin $5 at fraction 0.38 → $13.16); pure same-chain route → 0.
  - stale/missing inputs: missing gas for a chain → flat fallback + stale; missing fee →
    `cost_* = None`, route still emitted.
- `tests/test_pools_ingestor.py`: tick writes `gas_prices.json` + extended withdraw cache;
  fetch failure preserves previous file (last-known-good).
- `tests/test_api.py`: response carries the new fields; `None`-cost routes still listed.
- Golden test: updated only if the multi-hop response shape forces it (additive fields
  should not break it; investigate any math diff per CLAUDE.md rule).

---

## Deploy note

Implemented in the VT integration (`codee/` package, prod server) and mirrored to this repo,
same flow as T0–T4 (git-bundle; ingestor change requires service restart — NOT frontend-only).

## Phase-2 knobs (explicitly deferred)

Ranking reorder by net-after-cost at a user capital; cost-aware route pruning in the beam
search; slippage if swap legs ever appear; reward-token sale cost on harvest.
