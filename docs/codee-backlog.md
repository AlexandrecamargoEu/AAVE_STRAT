# Codee — Backlog

Tasks from Paul's feedback (`analise.md`, 30–31 May 2026) + findings from live-data validation.
Ordered by recommended priority. Status: `todo` unless noted.

---

## DEX Pools radar — **✅ DONE + DEPLOYED (11-jun-2026, server HEAD 7610653)**

Paul's priority request (11-jun, over any lending feature): overview of DEX pair pools for
dex↔cex strategy selection (Guto). Shipped: `dex_pools_snapshot` (replace per tick, second
cut over the already-fetched DefiLlama payload — zero extra network), pure
`services/dex/classify.py` (type via slug map + poolMeta markers; fee via unambiguous `%`
only; CEX-pairability vs the full ~871-coin Binance list with wrapper folding), endpoint
`GET /api/codee/dex/pools` (vol-1d desc), "DEX Pools" sub-tab with CEX icons ✓/◐/✗/? +
"CEX-pairable only" toggle. Spec `2026-06-11-codee-dex-pools-design.md`, plan
`2026-06-11-codee-dex-pools.md`. Live top rows: fluid-dex USDC-USDT $125M/d, aerodrome
WETH-USDC $109M/d, orca SOL-USDC $108M/d — flags sane (SPACEX-USDC=partial).
**Backlog follow-ups:** DEX staleness signal in /health + tab banner; DEX-vs-CEX price
spread per pair (natural step 2 for Guto); vol/TVL ratio column; type filter dropdown.

## GeckoTerminal 2nd DEX source — **✅ DONE + DEPLOYED (12-jun-2026, server HEAD 3df9f44)**

Fills the LP-DEX gap (Meteora/SunSwap/PumpSwap/Rhea/STON tail). Family-prefix dedup
(Paul: never double-list) + audit; liquidity row floor; adaptive crawl w/ page-cap 10
(GT anon limit), 3.5s throttle, 900s budget. 5 shakedown fixes same-day (PK dupes from
unstable pagination, punctuation-variant families, etc — all regression-tested).
Coverage ~120 unique DEXes, ~98.5% of CG top-100 LP volume. Plus protocol-level volume
fallback in the grouped view (overview/dexs, ~marked) where per-pool volume is absent.
**Follow-ups:** CG API key for depth (Byreal); add mantle/berachain to gt_networks
(Merchant Moe/Kodiak); DEX-vs-CEX price spread per pair (Guto step 2).

## Per-leg Binance spot/futures + top-50 type/fee backfill — **✅ DONE + DEPLOYED (12-jun-2026, server HEAD afbec21)**

Paul 12-jun: "usdc-sol = is sol on binance spot? On binance futures?" per pool, instead
of % per platform. Shipped: (1) keyless public exchangeInfo fetches (spot ~437 assets,
USD-M perps ~527) cached per tick w/ last-known-good; pure `cex_legs()` computes per-leg
{spot, fut, wd} on read; UI shows S✓F✓ markers per leg (wd in tooltip), grouped "% CEX"
column → "n/m fully spot-tradable". (2) Pool-type slug-suffix fallback (-v2/-amm→AMM,
-v3/-clmm/-cl→CL, -dlmm→LB) + verified explicit entries (fluid-dex/turbos CL, wombat
StableSwap, maverick-v2 LB) — cleared all 27 typeless top-50 DEXes. (3) Protocol-constant
default fees for fixed-fee forks ONLY (uniswap-v2/sushiswap/quickswap/pangolin 0.3%,
pancake-amm 0.25%; ~2k pools), read-time, flagged `fee_is_default`, rendered `0.3%*`;
variable-fee DEXes (orca/curve/fluid) stay "—" — never guessed. Vol-7d protocol-level
fallback (~marked, overview/dexs total7d) also shipped same day (fcb346a).

## GT 7d per-pool via OHLCV — **✅ FIXED + LIVE (15-jun-2026, server HEAD 97b120f)**

GT pools have no 7d in the pools API; we sum OHLCV/day candles. Took several rounds, each
verified against the prod DB + logs (authorized reads via `_ssh_helper`):
- **0% coverage** — crawl ate all 900s GT_TIME_BUDGET_S; OHLCV gated on `not deadline_hit`
  → never ran. Gave OHLCV its own GT_OHLCV_BUDGET_S=600 clock (ea3c1c9).
- **~66% of OHLCV calls 429'd** (crawl drains GT's minute quota) → 20s recovery nap on 429
  (0f63a53). ~50 enriched/tick.
- **Top-of-list pools never filled** (magma): fill order was by TVL but the table sorts by
  VOLUME — magma ($1.7M/day on $1.8M TVL) sat behind parked $50-180M-TVL Tron pools. Switched
  fill order to volume_1d desc (696ad65). **Verified: magma 7d=$13.7M, top-8-by-volume all
  filled, coverage 35%→53%.**
- **Tail froze in steady state** (only top-50 refreshed each tick): added per-pool
  volume_7d_at timestamp + rotation — uncovered-first by volume, then covered by oldest fetch (97b120f).
- **FINAL design — ACCUMULATION (47e0ddd):** verified (full CoinGecko onchain doc + live probes)
  that NO endpoint gives a 7d per pool — every pool endpoint incl. megafilter caps at h24; only
  OHLCV has multi-day. So rotation replaced by accumulation: new table `dex_pool_volume_daily`
  (pool_id, day, volume_usd); each tick records today's 24h from the crawl (FREE); OHLCV seeds a
  pool's prior 6 days ONCE (volume-first, rate-limited); volume_7d = SUM(last 7 days), shown only
  when all 7 present; older days pruned. Steady state = free + daily-fresh, no rate-limit fight.
  One-time ~5h re-seed after deploy (daily table starts empty). volume_7d_at column now unused.
**A CoinGecko API key would make the seed instant** (backlog follow-up). DefiLlama protocol
fallback can't help GT DEXes that report null volume there (10KSwap/JediSwap). LESSON: repeated
deploys restart the service mid-cycle (~25min/GT cycle), masking progress — let a cycle finish
before re-checking.

## Group-by-chain view — **✅ DONE + DEPLOYED (12-jun-2026, server HEAD 8b5f486)**

Paul 12-jun: "all AVAX pools between 3 dexs on AVAX organized by liquidity size."
Frontend-only: Group selector DEX | Chain | None replaces the group checkbox. Chain mode =
one summary row per chain (DEXes/pools/TVL/vol/Spot ✓), groups by TVL desc, expanded pools
by tvl_usd desc (liquidity, per Paul — DEX mode keeps volume order). Existing filters
(liquidity slider, pair search, CEX-only) compose upstream. Expansion keys mode-prefixed.
**Natural next (Paul's sequence done → "presentable"):** DEX-vs-CEX price spread per pair
(Guto step 2).
**Plus same-day fixes:** per-leg markers in fixed-width slots (straight columns, c92e5ff);
Fee APY↔Binance spacing (349dc12); DefiLlama-style hover help on DEX column headers
(ad32ab6); **9000% ghost spread on Cross-Chain (Paul offtopic report) = T2 actionable
filter was missing on crosschain+loops endpoints (only passive/multihop had it) — both
now filter server-side (9fa1c28)**.

## Gap-fill round 2 + Vol 7d sources — **✅ DONE + DEPLOYED (12-jun-2026, server HEAD 684295a)**

"Fill in the — results." (1) **Types**: 20 verified entries + suffix heuristic cleared
type gaps 40→17 projects (2c85048). (2) **Fees**: only protocol-CONSTANT fees added
(mdex 0.3%); variable-fee DEXes (orca/curve/fluid/ston.fi/dedust) stay "—" honestly —
GT exposes no per-pool fee. (3) **Vol 7d** — corrected an earlier wrong claim ("GT has
no 7d, must accumulate"). 7d IS available from two real sources, no accumulation needed:
(a) **protocol-level** DefiLlama overview/dexs total7d — already powers the grouped-view
fallback; added an alias map (`protocol_volume_aliases`) for renamed DEXes the fuzzy
matcher misses (rhea-finance→rhea-dex/ref-finance, $130M 7d; 2796624); (b) **per-pool**
GT OHLCV/day endpoint summed over 7 daily candles — the biggest GT pools (GT_OHLCV_TOP_N=75
by liquidity) get 1 call each per tick, throttled+budgeted, fail-open (684295a). rhea
gap was a name mismatch, not missing data. mim-swap/loopring genuinely absent from
DefiLlama DEX-volume → stay "—".

## Deposit capacity @ −1pp APY — **spec'd + planned, PARKED behind DEX radar (Paul's call)**

Paul's metric ("how much can we deposit with APY only moving 1%"). Spec
`2026-06-11-codee-deposit-capacity-design.md`, plan `2026-06-11-codee-deposit-capacity.md`
— ready to execute when prioritized. Anchors: GHO/Avax <$20k vs USDtb/ETH ~$21M.

---

## T0 — Symbol normalization (₮ glyph + variants) — **quick win, high impact**

**Status:** ✅ DONE + DEPLOYED (31-mai-2026, both repos, server HEAD cbf23a4; in-scope 824→849, 10 USD₮/USD₮0 pools recovered incl. Xlayer $49M) · **Effort:** small · **Priority:** 1

**Problem:** the symbol filter (`config/stable_symbols.json`, exact `.upper()` match) misses
pools whose ticker uses Tether's stylized glyph `₮` (U+20AE) or other unicode variants.
DefiLlama lists Tether as `USD₮` / `USD₮0`, which never equals `"USDT"` / `"USDT0"`.

**Impact (measured live, 31-mai-2026):** **16 lendable pools (tvl ≥ $10k) silently dropped**, incl:
- Xlayer `USD₮0` aave-v3 — **$49.3M** free liquidity
- Arbitrum `USD₮0` aave-v3 — $9.2M
- Celo `USD₮` aave-v3 — $2.19M  *(this is the leg in Paul's cross-chain route that we wrongly reported as "missing")*
- Hyperliquid `USD₮0` $5.1M, Ink `USD₮0` $5.1M, + 11 more

**Fix:** normalize symbols before matching — map `₮`→`T`, apply Unicode NFKD, strip to
ASCII alnum, uppercase. Apply in the ingestor's stable-symbol filter (and anywhere a pool
symbol is compared/grouped, e.g. cross-chain per-asset bucketing in `analyzer.py`). Keep the
ORIGINAL symbol for display; normalize only for matching/grouping.

**Tests:** `USD₮`→USDT matches; `USD₮0`→USDT0 matches; a genuinely non-stable symbol still
excluded; display symbol preserved.

---

## T1 — Asset filter on the tables (Paul: "filter by asset… look up usdc only")

**Status:** ✅ DONE + DEPLOYED (31-mai-2026, VT only; text input next to slider, client-side, ₮-normalized) · **Effort:** small · **Priority:** 2

A symbol filter next to the liquidity slider, client-side, instant feedback (Paul liked the
slider's live feel). Passive/cross-chain filter by `symbol`; loops by `asset_x`/`asset_y`.
Hide on rewards/history sub-tabs (like the slider).

---

## T2 — Actionable-protocol whitelist / flag (kills non-vanilla "junk")

**Status:** ✅ DONE + DEPLOYED (06-jun-2026, both repos; server HEAD `d614568`, AAVE_STRAT master `33594c5`). Plan `2026-06-06-codee-t2-actionable.md`. **Solution chosen over a hand-written whitelist:** DefiLlama protocol `category == "Lending"` as the self-maintaining base rule (618 Lending protocols live; validated 176/176 of our snapshot projects map; caught every junk case incl. peapods→Yield, y2k→Derivatives) + a 6-entry manual override file (`config/actionable_overrides.json`: include spark-savings/sky-lending/ethena-usde; exclude radiant-v2/credit/permapod — Alexandre's calls). Fail-open at every layer (DefiLlama outage → no filtering, never a blank radar; empty fetch keeps stale cache). Multi-hop graph filtered server-side; Passive carries `actionable` flag + UI hides non-lending by default behind a "Show non-lending" toggle with ✗ marker. **Verified live post-deploy: hops dist went {1:12, 2:38, 3:0, 4:0} → {1:50, 2:50, 3:50, 4:50}** (beam unblocked — the junk wall was also starving deep routes); no peapods/radiant in any path; top route now silo-v2 55.9% (real lender) vs fake 445% before; passive top1 = peapods 507.8% `actionable=false` (hidden by default, revealable). · **Effort:** small–medium · **Priority:** 3

**Why:** Paul couldn't find the `peapods-finance` "USDC 507%" option on its UI — because
peapods isn't a plain lending deposit (leveraged pods); the 507% isn't an executable supply
APY. These pollute the radar. Don't hard-delete — flag + let the user toggle (consistent
with "never silently drop").

---

## T3 — Starting-capital selector: USDC / USDT / ETH / BTC (Binance-withdrawable)

**Status:** ✅ DONE + DEPLOYED (31-mai-2026, both repos, server HEAD 196895b). Anchor selector + universe expansion to ETH/BTC + signed Binance capital/config gate (withdraw map cached per tick; real map populated in prod). Spec `2026-05-31-codee-starting-capital-design.md`, plan `2026-05-31-codee-starting-capital.md`. · **Effort:** medium

Paul: "options to use USDC/USDT/ETH/BTC as starting capital that Binance offers withdrawal
options for." Two parts:
1. **Expand the universe beyond stablecoins** to include ETH/BTC families (live: 434 ETH-family
   + 251 BTC-family lendable pools exist in DefiLlama). New asset-class config, not just
   `stable_symbols`.
2. **Anchor routes to the chosen start asset** and constrain to Binance-withdrawable assets;
   the entry leg = that asset.

Design questions: price-risk framing for volatile collateral (this is the "delta-neutral
volatile-collateral loops" deferred to Phase 2 in CLAUDE.md). Brainstorm before building.

---

## T4 — Multi-hop cross-chain chains (Paul: "we're missing many options")

**Status:** ✅ DONE + DEPLOYED (06-jun-2026, both repos; server HEAD `527c6fe`, AAVE_STRAT master `aae2be4`). Spec `2026-05-31-codee-multihop-design.md`, plan `2026-06-06-codee-multihop.md`. Shipped: **§0 incentive aggregators** (Merkl `action=LEND` + ACI Merit client, max-across-sources overlay, `incentive_conditional` for Self, `aci_incentives.json` cache — verified live: Celo WETH reward 2.50% / Celo USD₮ 9.54% via `aci_merit`; 60 pools enriched by `merkl_lend`); **Binance deposit map** + dual `{withdraw,deposit}` cache; **pure beam-search `enumerate_multihop_paths`** (cap 4 hops, ends on supply, chain must change, Binance bridge gate both directions); **`/api/codee/routes/multihop`**; **Multi-Hop sub-tab** with client-side Max-hops selector. ⚠️ Top live routes run through peapods-finance junk APYs → T2 whitelist is now the highest-value next task. · **Effort:** large · **Priority:** 5

Today `cross_chain_carry` is **single-hop, same-asset, stablecoin-only**. Paul wants
multi-leg, cross-asset chains across N chains, e.g.:
> USDC@Sonic (supply 7.4%) → borrow WETH (0.36%) → bridge → WETH@Celo (supply) → borrow
> USD₮@Celo (1.9%) → bridge → USDT@Avax (supply 4.9%) → borrow BTC.B (0.12%) → continue.

Model: graph/pathfinding over `(chain, asset)` lending nodes, edges = borrow→bridge→supply;
roughly delta-neutral per asset (borrow X, re-supply X elsewhere). Requirements:
- **Reward-APY coverage** (see open question below — DefiLlama misses Aave Merit-type incentives).
- **Bridge-availability + cost model** (which chains/assets are bridgeable; ≤$1 gate is Phase 2).
- Handle missing legs gracefully; respect per-pool LTV / health-factor for leverage.

Phase 2/3 scope.

---

## Open question — confirm Celo WETH supply 4.2% (reward-coverage gap)

Paul's route lists "WETH on Aave Celo — 4.2%", but live sources disagree:
- DefiLlama: `apyBase=0.015%`, `apyReward=None`, `rewardTokens=None` — not present.
- Merkl (Celo): only LP campaigns (`USD₮-WETH` Uniswap/Ichi), **no Aave WETH supply incentive**.

So 4.2% isn't in any source we index. Most likely **Aave Merit** (off-chain/claimable
incentive shown on app.aave.com) — consistent with the documented "DefiLlama misses Aave
Merit" gap. **Action:** confirm via on-chain `UiIncentiveDataProvider` (Celo) or ask Paul
which screen; if real & systematic, it motivates a reward-coverage upgrade feeding T4.

**Note:** validation also confirmed our **borrow-side data is solid** — Paul's borrow rates
matched DefiLlama exactly (Sonic WETH 0.36%, Celo USD₮ 1.89%, Avax BTC.B 0.12%). The gaps are
on the **supply-incentive** side + symbol normalization (T0).
