"""Pydantic response schemas — the contract between API and dashboard."""
from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str                    # 'ok' | 'degraded' | 'warming_up'
    last_snapshot_at: int | None
    snapshot_age_s: int | None
    stale: bool
    pool_count_total: int          # all pools in pools_snapshot (active + inactive)
    pool_count_in_scope: int       # only status='active' pools
    join_rate: float | None
    lav_coverage_pct: float | None  # share of in-scope pools with lav_uncertain=0
    quality_flags: dict[str, int]
    reward_active_pools: int
    last_error: str | None = None


class CostLegModel(BaseModel):
    kind: str                              # supply | borrow | bridge | transfer | repay | withdraw
    chain: str
    detail: str
    usd: float | None


class PassiveRoute(BaseModel):
    chain: str
    project: str
    symbol: str
    effective_apy: float
    tvl_usd: float
    quality_flag: str
    entry_asset_classes: list[str] = []
    binance_withdrawable: bool | None = None
    incentive_conditional: bool = False
    reward_uncertain: bool = False        # Merkl campaign exists but vault-unattributable — verify
    actionable: bool = True               # False = not a plain lending deposit (T2)
    cost_entry_usd: float | None = None    # None = no cost data (fail-open) — render "—"
    cost_exit_usd: float | None = None
    cost_cycle_usd: float | None = None    # entry + mirrored exit
    min_capital_usd: float | None = None   # smallest capital Binance physically moves (withdrawMin/fraction)
    cost_stale: bool = False               # any component from last-known-good / flat fallback
    cost_breakdown: list[CostLegModel] = []


class LoopRoute(BaseModel):
    chain: str
    plat_a: str
    asset_x: str
    plat_b: str
    asset_y: str
    avg_supply: float
    avg_borrow: float
    spread: float
    leverage: float
    gross_apy: float
    min_tvl_usd: float
    entry_asset_classes: list[str] = []
    binance_withdrawable: bool | None = None


class CrossChainRoute(BaseModel):
    symbol: str
    supply_chain: str
    supply_project: str
    supply_apy: float
    borrow_chain: str
    borrow_project: str
    borrow_apr: float
    spread: float
    pre_bridge_ceiling: bool = True
    available_liquidity_usd: float | None = None
    entry_asset_classes: list[str] = []
    binance_withdrawable: bool | None = None


class PoolHistoryPoint(BaseModel):
    ts: int
    source: str
    supply_apy_base: float | None
    supply_apy_reward: float | None
    borrow_apr_base: float | None
    borrow_apr_reward: float | None
    tvl_usd: float | None
    utilization: float | None


class PoolSummary(BaseModel):
    """Compact row for pool browser (GET /pools/snapshot)."""
    pool_id: str
    chain: str
    project: str
    symbol: str
    tvl_usd: float
    supply_apy_base: float
    supply_apy_reward: float
    borrow_apr_base: float | None
    borrow_apr_reward: float | None
    quality_flag: str
    lav_uncertain: int


class PoolsSnapshotPage(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[PoolSummary]


class RewardsCoverageResponse(BaseModel):
    pools_in_scope: int
    pools_with_classified_reward: int        # lav_uncertain = 0
    lav_coverage_pct: float | None           # = classified / in_scope
    pools_with_merkl_borrow_rebate: int      # reward_source = 'merkl'
    reward_active_pools: int                 # supply_apy_reward > 0


class ChainSummary(BaseModel):
    chain: str
    pool_count: int
    avg_supply_apy_effective: float | None
    avg_borrow_apr_effective: float | None
    avg_spread: float | None


class StrategyHistoryPoint(BaseModel):
    ts: int
    best_passive_apy: float | None
    best_loop_spread: float | None
    best_crosschain_spread: float | None
    reward_active_pools: int | None


class MultiHopNode(BaseModel):
    chain: str
    project: str
    symbol: str
    supply_apy: float | None = None       # effective supply APY of this leg


class MultiHopBorrow(BaseModel):
    symbol: str                            # borrowed asset (normalized)
    borrow_apr: float                      # effective borrow APR paid on that leg


class MultiHopRoute(BaseModel):
    path: list[MultiHopNode]
    borrows: list[MultiHopBorrow] = []     # one per transition (len == hops-1)
    net_apy: float
    hops: int
    bridge_cost_usd: float
    min_liquidity_usd: float
    entry_asset_classes: list[str] = []
    incentive_conditional: bool = False   # any leg has a Self-gated incentive
    cost_entry_usd: float | None = None    # None = no cost data (fail-open) — render "—"
    cost_exit_usd: float | None = None
    cost_cycle_usd: float | None = None    # entry + mirrored exit
    min_capital_usd: float | None = None   # smallest capital Binance physically moves (withdrawMin/fraction)
    cost_stale: bool = False               # any component from last-known-good / flat fallback
    cost_breakdown: list[CostLegModel] = []


class DexPoolLeg(BaseModel):
    """One leg of a DEX pair: Binance availability per asset (wrapper-folded).
    None = no Binance data cached for that market (renders '?')."""
    sym: str                     # original leg ticker, e.g. WETH
    spot: bool | None            # tradable on Binance spot
    fut: bool | None             # has a USD-M perpetual
    wd: bool | None              # deposit/withdrawable (capital/config)


class DexPool(BaseModel):
    """One DEX pair pool (dex<->cex radar)."""
    pool_id: str
    chain: str
    project: str
    symbol: str                  # the pair, e.g. WETH-USDC
    pool_type: str               # CL | AMM | StableSwap | Weighted | LB | ?
    fee_pct: float | None        # trading fee tier; None = protocol doesn't expose it
    fee_is_default: bool = False  # fee filled from the protocol's FIXED fee (renders '*')
    fee_is_dynamic: bool = False  # adaptive/per-block fee (Algebra); value is a per-cycle snapshot
    tvl_usd: float
    volume_1d: float | None
    volume_7d: float | None
    apy_base: float | None       # fee APY (DefiLlama, trading fees only)
    cex_match: str               # full | partial | none | ?
    legs: list[DexPoolLeg] = []  # per-leg spot/futures/withdraw flags (computed on read)
    source: str = "llama"        # 'llama' | 'gt' (GeckoTerminal gap-fill)
    updated_at: int
