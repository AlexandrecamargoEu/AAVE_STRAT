# Codee — Deposit capacity @ −1pp APY + Deposited surfaced

**Date:** 2026-06-11
**Status:** design — pending spec review
**Origin:** Paul (10-jun, after the GHO/Avalanche discussion): *"How much we can deposit with
the APY% only moving 1% would be the best metric."* Plus his earlier point that the Liquidity
column confused him (it shows withdrawable, he expected deposited). Live motivating contrast,
verified same day: GHO/Avalanche (util 91%, above the rate-curve kink) supports only ~$10-20k
before the APY collapses, while USDtb/Ethereum (util 73%, below kink) absorbs ~$48M for the
same −1pp move. Same-looking headline APYs, 1000× different capacity.

---

## Goal & scope

Per passive pool, compute **how much new deposit the pool absorbs before its effective APY
drops by 1 percentage point**, and surface it as a `Cap −1%` column. Also surface the total
**deposited** amount (what protocol UIs show as market size) inside the route panel, ending
the deposited-vs-withdrawable confusion. Passive tab only.

### Confirmed decisions (locked with Alexandre, 11-jun)

- **Coverage: compute for ALL pools, two confidence tiers** (option A — matches the house
  "compute + flag" pattern, e.g. LAV "B?"). Tier 1 = Aave-family protocols (aave-v3/v4 +
  forks: spark, kinza-finance, lendle, zerolend, …) → clean number. Tier 2 = everything else
  → same math with a CONSERVATIVE kink assumption + `~` marker (tooltip: interest-rate curve
  not verified). Rationale for not hiding tier 2: the top of our passive board is mostly
  non-Aave (silo, euler, fluid, morpho…) — blanking the column where Paul looks would defeat
  the metric. Conservative bias errs in the safe direction (understates capacity).
- **UI: one new table column** (`Cap −1%`), `Liquidity` (withdrawable) stays as-is,
  `Deposited` lives in the expandable panel (option A). Bonus: the panel's capital input
  turns warn-red when typed capital exceeds capacity ("rate impact > 1%").
- **Threshold semantics: −1 percentage point on the TOTAL effective APY** the user sees
  (organic + LAV-discounted reward, both effects combined) — literal reading of Paul's
  metric (option A). Fixed constant; a relative (−10%) variant is a Phase-2 toggle if low-
  yield pools ever make it misleading.
- **Multihop: out of scope** — per-leg capacity (borrow legs bound by available liquidity,
  supply legs by this metric) is a different problem; revisit after Paul uses the passive
  version.

**Out of scope (YAGNI):** on-chain reading of per-pool interest-rate strategy params (would
make tier 1 exact; revisit if the estimate proves off); Aave supply-cap headroom (needs
on-chain reads; documented limitation); capacity for borrow legs; UI threshold configurator.

---

## The math (new pure module `services/routes/capacity.py` — analyzer/costs twin)

Inputs per pool (ALL already in `pools_snapshot` — zero new ingestion):
`S` = `total_supply_usd`, `B` = `total_borrow_usd`, `u₀ = B/S` (utilization),
`s₀` = `supply_apy_base` (organic), `e₀` = effective APY (organic + LAV-discounted reward,
as computed by the analyzer), `r₀ = e₀ − s₀` (effective reward component).

Depositing `X` leaves `B` unchanged and grows `S`. Let `y = S/(S+X) ∈ (0,1]`:

- **Organic** follows the kinked-utilization model below the kink with zero base rate
  (true for ~all stables): `borrow(u) ∝ u`, so `supply_organic(u) ∝ u²`, calibrated through
  the observed point — `organic(X) = s₀·y²`. Calibration absorbs slope1/reserve-factor/kink
  jointly; none are needed individually.
- **Reward dilution is model-free and exact for any protocol:** fixed-budget emissions
  spread over more TVL — `reward(X) = r₀·y`.

Solve `s₀·y² + r₀·y = e₀ − Δ` (Δ = 1pp):

```
y* = ( −r₀ + sqrt(r₀² + 4·s₀·(e₀ − Δ)) ) / (2·s₀)      s₀ > 0
y* = (e₀ − Δ) / r₀                                       s₀ = 0 (pure-reward pool)
capacity X = S · (1 − y*) / y*
```

**Branch handling, by assumed kink `k`:**
- `u₀ ≤ k` (below kink): the formula above; mode `modeled`. (Deposits only push `u` further
  below the kink, so the branch stays valid.)
- `u₀ > k` (above kink — the GHO case): the current point sits on the steep slope2 branch
  whose slope is unobservable from one point. Report the **upper bound** `X ≤ B/k − S`
  (deposit that brings utilization down to the kink); mode `upper_bound`, rendered `<$X`.
  Honest: the true −1pp capacity is smaller (slope2 is typically 10–60× slope1).
- **Null cases → `None`** (render "—"): `S` or `B` missing (borrow-side join covers ~47% of
  pools; supply-only pools have no utilization economics), `u₀ = 0`, or `e₀ ≤ Δ` (dropping
  1pp would mean ≤0% — metric meaningless).

**Kink assumptions** (new config `config/ir_models.json`):

```json
{
  "aave_family": ["aave-v3", "aave-v4", "spark", "kinza-finance", "lendle",
                   "zerolend", "seamless-protocol", "avalon-finance"],
  "kink": { "tier1_stable": 0.90, "tier1_volatile": 0.80, "tier2": 0.80 }
}
```

Tier 1 (project in `aave_family`): kink 0.90 for stable symbols, 0.80 for ETH/BTC-class.
Tier 2 (everything else): kink 0.80 — conservative on purpose: a lower assumed kink
classifies more pools as "above kink" → upper-bound mode → never overstates capacity.
Output flag `estimated = (tier == 2)` drives the `~` marker.

**Validation anchors (live data, 10-jun):**
- GHO @ aave-v3/Avalanche: S=$1.72M, B=$1.57M, u₀=91.2% > 0.90 → upper bound
  `1.567/0.90 − 1.721 ≈ $20k` → renders `<$20k`. Matches the observed rate collapse
  (14.5%→8.0% on a 1.7pp utilization move).
- USDtb @ aave-v3/Ethereum: S=$135.6M, B=$99.7M, u₀=73.5%, s₀=2.16, r₀=3.4, e₀=5.56 →
  `y* = (−3.4 + √(3.4² + 4·2.16·4.56)) / (2·2.16) ≈ 0.866` → modeled ≈ **$21M**.
  (Earlier chat quoted ~$48M from an organic-only draft of the math; with reward dilution
  included — decision A — the correct figure is ~$21M. The 1000× contrast vs GHO stands.)

Function signature (pure, injected tables, no I/O):

```python
def deposit_capacity(pool: dict, effective_apy: float, *, aave_family: set[str],
                     kinks: dict, stable_fn) -> CapacityResult | None
# volatile = not stable_fn(symbol); no separate asset_class lookup needed
# CapacityResult(capacity_usd: float, mode: str, estimated: bool)   # mode: modeled|upper_bound
```

## API (additive on `PassiveRoute`)

```
deposited_usd: float | None        # total_supply_usd; fallback tvl_usd for supply-only pools
deposit_capacity_usd: float | None # None = not computable (render "—")
capacity_mode: str | None          # 'modeled' | 'upper_bound'
capacity_estimated: bool = False   # tier-2 → "~" marker in UI
```

Router computes per route from the snapshot row (it already joins the pool dict); the
analyzer stays untouched. The effective APY fed to the math is the route's `effective_apy`
(LAV discount already applied — the reward component dilutes identically either way).

## UI (VT `web/index.html`, Passive view)

- Passive's `Liquidity` column header renames to **`Avail.`** (the value is unchanged:
  withdrawable liquidity) — the ambiguous header was the root of Paul's confusion; other
  tabs and the slider label stay as they are.
- New right-aligned column **`Cap −1%`** after `Avail.`:
  `$21M` (modeled tier 1) · `~$30k` (tier 2, tooltip "estimate — interest-rate curve not
  verified") · `<$20k` (upper bound, amber — "above the rate-curve kink; true capacity is
  lower") · `—` (not computable). When upper-bound and tier-2 combine, the `<` prefix wins
  the cell and the tooltip carries both caveats.
- Expandable panel, VIABILITY block gains two lines above the capital input:
  `Deposited` and `Deposit capacity (−1pp APY)`.
- Capital input: when typed capital > capacity, the input and a hint turn warn-red
  ("rate impact > 1%"). Fires for both modes (in `upper_bound` mode the true capacity is
  even lower, so the warning is a fortiori correct); no warning when capacity is None.
  Pure JS, same recalc-on-keystroke path as payback/drag.
- Formatting reuses `codeeFmtTvl`-style abbreviations.

## Testing (TDD, offline, hand-computed)

Pure module (`tests/test_capacity.py`):
- USDtb-shaped below-kink: S=135.6M, B=99.68M, s₀=2.16, r₀=3.4 → capacity ≈ hand-derived
  value (~$21M); mode `modeled`.
- GHO-shaped above-kink: S=1.721M, B=1.567M, kink .90 → `upper_bound`, capacity ≈ $20k.
- Pure-reward pool (s₀=0): linear dilution formula.
- Tier 2 project → `estimated=True` and kink .80 branch test.
- Null paths: missing S/B → None; e₀ ≤ 1 → None; u₀=0 → None.
- Conservativeness is in the MODE, not the value: a pool with u₀ between 0.80 and 0.90
  reports `modeled` under tier 1 but `upper_bound` under tier 2 (the `<` marker is the
  conservative signal — the numeric bound itself may exceed the tier-1 modeled value).

API test: passive response carries the 4 new fields; pool without borrow data → capacity
None, route still listed. Golden test untouched (additive fields).

## Deploy

Backend + config changed → service restart. Mirror backend+tests to AAVE_STRAT (frontend
VT-only, established pattern). Verify live: GHO/Avax shows `<$20k`-ish, a large mainnet
aave stable shows tens of millions, top-of-board non-Aave rows show `~$…`.

## Phase-2 knobs (deferred)

Exact tier-1 curves via on-chain IR-strategy reads; Aave supply-cap headroom; relative
(−10%) threshold toggle; per-leg capacity on multihop; same metric on the loops tab.
