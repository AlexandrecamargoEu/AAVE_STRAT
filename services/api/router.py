"""FastAPI endpoints. Reads from DB (and analyzer for derived rankings).
No business logic here — orchestrates DB reads + analyzer calls + serialization.
"""
import json
import time
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query

from config.config import (
    settings, asset_class, normalize_symbol, load_chains, load_actionable_overrides,
    load_gas_config, load_dex_types, load_dex_fee_abi,
)
from db.sqlite_client import SqliteClient
from services.pools.actionable import is_actionable
from services.api.models import (
    HealthResponse, PassiveRoute, LoopRoute, CrossChainRoute, PoolHistoryPoint,
    PoolSummary, PoolsSnapshotPage, RewardsCoverageResponse, ChainSummary,
    MultiHopNode, MultiHopBorrow, MultiHopRoute, CostLegModel,
    DexPool, DexPoolLeg, StrategyHistoryPoint,
)
from services.dex.classify import cex_legs
from services.routes.analyzer import (
    enumerate_same_chain_loops, rank_passive_supply, cross_chain_carry,
    enumerate_multihop_paths,
)
from services.routes.costs import multihop_route_cost, passive_route_cost, RouteCost


router = APIRouter(prefix="/api/codee")


def _classes(*symbols: str | None) -> list[str]:
    """Distinct Binance starting-capital classes among the given tickers, order-stable."""
    out: list[str] = []
    for s in symbols:
        c = asset_class(s)
        if c and c not in out:
            out.append(c)
    return out


def _read_binance_cache() -> dict:
    """Fail-open read of BINANCE_WITHDRAW_CACHE. Returns {} on any error."""
    try:
        return json.loads(Path(settings.BINANCE_WITHDRAW_CACHE).read_text())
    except Exception:
        return {}


def _load_bridge_maps(raw: dict | None = None) -> dict[str, dict[str, set]]:
    """{'withdraw': {class:set(chains)}, 'deposit': {...}}. Backward compatible:
    the pre-T4 cache was the flat withdraw-only dict.
    Pass a pre-read dict as `raw` to avoid a second file read."""
    if raw is None:
        raw = _read_binance_cache()
    if "withdraw" in raw:
        return {"withdraw": {k: set(v) for k, v in raw["withdraw"].items()},
                "deposit": {k: set(v) for k, v in raw.get("deposit", {}).items()}}
    return {"withdraw": {k: set(v) for k, v in raw.items()}, "deposit": {}}


def _load_withdraw_map() -> dict[str, set]:
    """Read the Binance withdraw map (class -> set(chains)). Empty if absent/unreadable."""
    return _load_bridge_maps()["withdraw"]


def _load_cost_tables(bw: dict | None = None) -> dict:
    """Everything costs.py needs, read fail-open from the tick caches.
    Pass a pre-read Binance cache dict as `bw` to avoid a second file read."""
    try:
        gp = json.loads(Path(settings.GAS_PRICES_CACHE).read_text())
    except Exception:
        gp = {}
    if bw is None:
        bw = _read_binance_cache()
    return {
        "units": load_gas_config()["gas_units"],
        "gas_table": gp.get("chains") or {},
        "class_usd": gp.get("class_usd") or {},
        "fees": bw.get("fees") or {},
        "mins": bw.get("mins") or {},
        "absent": not gp,            # no gas cache at all -> everything is stale
    }


def _cost_fields(rc: RouteCost) -> dict:
    return dict(
        cost_entry_usd=rc.entry_usd, cost_exit_usd=rc.exit_usd,
        cost_cycle_usd=rc.cycle_usd, min_capital_usd=rc.min_capital_usd,
        cost_stale=rc.stale,
        cost_breakdown=[CostLegModel(kind=l.kind, chain=l.chain, detail=l.detail, usd=l.usd)
                        for l in rc.legs],
    )


def _load_aci_map() -> dict[tuple[str, str], dict]:
    """ACI incentive cache: {(chain, NORM_SYM): {'merit':x,'self':y}}. {} if absent."""
    try:
        raw = json.loads(Path(settings.ACI_INCENTIVES_CACHE).read_text())
        return {(k.split("|")[0], k.split("|")[1]): v for k, v in raw.items()}
    except Exception:
        return {}


def _load_categories() -> dict[str, str]:
    """Protocol-categories cache ({project: category}); {} if absent (fail-open)."""
    try:
        return json.loads(Path(settings.PROTOCOL_CATEGORIES_CACHE).read_text())
    except Exception:
        return {}


def _is_conditional(chain: str, symbol: str, aci: dict) -> bool:
    """True when an ACI 'self' (zkPoH-gated) incentive applies to this chain/asset."""
    e = aci.get((chain, normalize_symbol(symbol)))
    return bool(e and e.get("self"))


def _withdrawable(classes: list[str], chain: str, wmap: dict[str, set]) -> bool | None:
    """True/False if any class can/can't reach `chain`; None when no class, or the map
    is absent/all-empty (no Binance data — never hide on missing data)."""
    if not classes or not any(wmap.values()):
        return None
    return any(chain in wmap.get(c, set()) for c in classes)


# Wire the DB instance at app startup (see main.py)
_db: SqliteClient | None = None
def set_db(db: SqliteClient) -> None:
    global _db
    _db = db
def get_db() -> SqliteClient:
    if _db is None:
        raise HTTPException(503, "database not initialized")
    return _db


async def _load_pools(db: SqliteClient) -> list[dict]:
    """Snapshot rows as dicts the analyzer expects (DefiLlama-shaped).

    Note: `tvlUsd` is DefiLlama's TVL, which for a lending pool is already the
    *net* available liquidity (supplied − borrowed) — e.g. Aave Sonic USDC reports
    tvlUsd ≈ $0.28M against $3.5M supplied / $3.2M borrowed. It's NOT NULL for every
    pool, so the UI liquidity slider filters on it (via tvl_usd / min_tvl_usd /
    available_liquidity_usd). The exact net column `available_liquidity` (= tsu − tbu)
    is nullable for supply-only pools, so it's intentionally not used as the slider field.
    """
    rows = await db.fetch_all("""
        SELECT pool_id, chain, project, symbol, tvl_usd,
               supply_apy_base, supply_apy_reward,
               borrow_apr_base, borrow_apr_reward,
               ltv, utilization, total_supply_usd, total_borrow_usd,
               quality_flag, reward_source, status
        FROM pools_snapshot
        WHERE status = 'active'
    """)
    pools = []
    for (pid, chain, project, symbol, tvl,
         sb, sr, bb, br, ltv, util, tsu, tbu, qf, rsrc, _st) in rows:
        pools.append({
            "pool": pid, "chain": chain, "project": project, "symbol": symbol,
            "tvlUsd": tvl,
            "apyBase": sb, "apyReward": sr,
            "apyBaseBorrow": bb, "apyRewardBorrow": br,
            "ltv": ltv, "utilization": util,
            "totalSupplyUsd": tsu, "totalBorrowUsd": tbu,
            "quality_flag": qf, "reward_source": rsrc,
        })
    return pools


@router.get("/health", response_model=HealthResponse)
async def health(db: SqliteClient = Depends(get_db)):
    now = int(time.time())
    row = await db.fetch_one("SELECT MAX(updated_at) FROM pools_snapshot")
    last = row[0] if row else None
    age = (now - last) if last else None
    stale = (age is not None and age > settings.STALENESS_BANNER_HOURS * 3600)

    rows = await db.fetch_all(
        "SELECT quality_flag FROM pools_snapshot WHERE status='active'"
    )
    qf_count = Counter(r[0] for r in rows)
    n_active = len(rows)

    n_reward = (await db.fetch_one(
        "SELECT COUNT(*) FROM pools_snapshot WHERE status='active' AND supply_apy_reward > 0"
    ))[0]
    n_borrow = (await db.fetch_one(
        "SELECT COUNT(*) FROM pools_snapshot WHERE status='active' AND borrow_apr_base IS NOT NULL"
    ))[0]
    join_rate = (n_borrow / n_active) if n_active else None

    # Total pools (all statuses, not just active)
    total_row = await db.fetch_one("SELECT COUNT(*) FROM pools_snapshot")
    pool_count_total = total_row[0] if total_row else 0

    # LAV coverage: share of in-scope pools with lav_uncertain=0
    if n_active > 0:
        cov_row = await db.fetch_one(
            "SELECT COUNT(*) FROM pools_snapshot WHERE status='active' AND lav_uncertain=0"
        )
        lav_coverage_pct = (cov_row[0] / n_active) if cov_row else None
    else:
        lav_coverage_pct = None

    # last_error placeholder: hook for Phase 2 error tracking. Today the ingestor
    # logs but does not persist its last exception. Leaving as None is honest;
    # populating it would require a new table or in-memory state we don't yet have.
    last_error_msg: str | None = None

    if last is None:
        status_str = "warming_up"
    elif stale:
        status_str = "degraded"
    else:
        status_str = "ok"

    return HealthResponse(
        status=status_str,
        last_snapshot_at=last, snapshot_age_s=age, stale=stale,
        pool_count_total=pool_count_total,
        pool_count_in_scope=n_active,
        join_rate=join_rate,
        lav_coverage_pct=lav_coverage_pct,
        quality_flags=dict(qf_count),
        reward_active_pools=n_reward,
        last_error=last_error_msg,
    )


@router.get("/routes/passive", response_model=list[PassiveRoute])
async def routes_passive(db: SqliteClient = Depends(get_db), limit: int = Query(50, le=500)):
    pools = await _load_pools(db)
    wmap = _load_withdraw_map()
    aci = _load_aci_map()
    cats = _load_categories()
    ovr = load_actionable_overrides()
    ranked = rank_passive_supply(pools)
    tables = _load_cost_tables()
    out = []
    by_id = {(p["chain"], p["project"], p["symbol"]): p for p in pools}
    for r in ranked[:limit]:
        p = by_id.get((r.chain, r.project, r.symbol))
        cls = (_classes(r.symbol) or [None])[0]
        rc = passive_route_cost(r.chain, r.project, cls or "USDC",
                                units=tables["units"], gas_table=tables["gas_table"],
                                fees=tables["fees"], mins=tables["mins"],
                                class_usd=tables["class_usd"])
        cf = _cost_fields(rc)
        if tables["absent"]:
            cf["cost_stale"] = True
        out.append(PassiveRoute(
            chain=r.chain, project=r.project, symbol=r.symbol,
            effective_apy=r.effective_apy, tvl_usd=r.min_tvl_usd,
            quality_flag=p["quality_flag"] if p else "ok",
            entry_asset_classes=_classes(r.symbol),
            binance_withdrawable=_withdrawable(_classes(r.symbol), r.chain, wmap),
            incentive_conditional=_is_conditional(r.chain, r.symbol, aci),
            reward_uncertain=bool(p and p.get("reward_source") == "merkl_uncertain"),
            actionable=is_actionable(r.project, cats, ovr),
            **cf,
        ))
    return out


@router.get("/routes/loops", response_model=list[LoopRoute])
async def routes_loops(db: SqliteClient = Depends(get_db), limit: int = Query(50, le=500),
                       positive_only: bool = True):
    pools = await _load_pools(db)
    wmap = _load_withdraw_map()
    # T2 actionable rule, server-side like multihop — junk Yield/Derivatives supply
    # APYs otherwise fabricate loop legs (Paul 12-jun: 9000% ghost spreads)
    cats = _load_categories()
    ovr = load_actionable_overrides()
    pools = [p for p in pools if is_actionable(p.get("project"), cats, ovr)]
    loops = enumerate_same_chain_loops(pools)
    out = []
    for r in loops:
        if positive_only and r.spread <= 0:
            continue
        out.append(LoopRoute(
            chain=r.chain, plat_a=r.plat_a or "", asset_x=r.asset_x or "",
            plat_b=r.plat_b or "", asset_y=r.asset_y or "",
            avg_supply=r.avg_supply, avg_borrow=r.avg_borrow,
            spread=r.spread, leverage=r.leverage, gross_apy=r.effective_apy,
            min_tvl_usd=r.min_tvl_usd,
            entry_asset_classes=_classes(r.asset_x, r.asset_y),
            binance_withdrawable=_withdrawable(_classes(r.asset_x, r.asset_y), r.chain, wmap),
        ))
        if len(out) >= limit:
            break
    return out


@router.get("/routes/crosschain", response_model=list[CrossChainRoute])
async def routes_crosschain(db: SqliteClient = Depends(get_db), limit: int = Query(50, le=500)):
    pools = await _load_pools(db)
    wmap = _load_withdraw_map()
    # T2 actionable rule, server-side like multihop (Paul 12-jun: a 9000% "spread"
    # was a non-lending junk pool on the supply side). Fail-open: no categories
    # cache -> no filtering, never a blank radar.
    cats = _load_categories()
    ovr = load_actionable_overrides()
    pools = [p for p in pools if is_actionable(p.get("project"), cats, ovr)]
    rows = cross_chain_carry(pools)
    return [CrossChainRoute(
        symbol=r.symbol,
        supply_chain=r.supply_chain, supply_project=r.supply_project, supply_apy=r.supply_apy,
        borrow_chain=r.borrow_chain, borrow_project=r.borrow_project, borrow_apr=r.borrow_apr,
        spread=r.spread, pre_bridge_ceiling=r.pre_bridge_ceiling,
        available_liquidity_usd=r.available_liquidity_usd,
        entry_asset_classes=_classes(r.symbol),
        binance_withdrawable=_withdrawable(_classes(r.symbol), r.supply_chain, wmap),
    ) for r in rows[:limit]]


@router.get("/routes/multihop", response_model=list[MultiHopRoute])
async def routes_multihop(db: SqliteClient = Depends(get_db),
                          capital: str | None = Query(None),
                          limit: int = Query(50, le=200)):
    """Multi-hop Binance-routable carry chains, enumerated to the hard 4-hop cap.
    The client filters depth locally on each route's `hops` field."""
    pools = await _load_pools(db)
    cats = _load_categories()
    ovr = load_actionable_overrides()
    pools = [p for p in pools if is_actionable(p.get("project"), cats, ovr)]
    bw_raw = _read_binance_cache()
    maps = _load_bridge_maps(bw_raw)
    aci = _load_aci_map()
    bridge_costs = {c: (cfg.get("bridge_cost_usd") if cfg.get("bridge_cost_usd") is not None else 1.0)
                    for c, cfg in load_chains()["chains"].items()}
    paths = enumerate_multihop_paths(pools, maps["withdraw"], maps["deposit"], bridge_costs,
                                     capital_class=capital, limit=limit)
    tables = _load_cost_tables(bw=bw_raw)
    out = []
    for p in paths:
        entry_cls = p.entry_asset_class or asset_class(p.nodes[0][2])
        rc = multihop_route_cost(
            p.nodes, p.borrow_legs, p.fractions, entry_cls,
            units=tables["units"], gas_table=tables["gas_table"],
            fees=tables["fees"], mins=tables["mins"],
            class_usd=tables["class_usd"], asset_class_fn=asset_class)
        cf = _cost_fields(rc)
        if tables["absent"]:
            cf["cost_stale"] = True
        out.append(MultiHopRoute(
            path=[MultiHopNode(chain=c, project=pr, symbol=s,
                               supply_apy=(p.supply_apys[i] if i < len(p.supply_apys) else None))
                  for i, (c, pr, s) in enumerate(p.nodes)],
            borrows=[MultiHopBorrow(symbol=bs, borrow_apr=ba) for (bs, ba) in p.borrow_legs],
            net_apy=p.net_apy, hops=p.hops, bridge_cost_usd=p.bridge_cost_usd,
            min_liquidity_usd=p.min_liquidity_usd,
            entry_asset_classes=[p.entry_asset_class] if p.entry_asset_class else [],
            incentive_conditional=any(_is_conditional(c, s, aci) for (c, _pr, s) in p.nodes),
            **cf,
        ))
    return out


@router.get("/dex/pools", response_model=list[DexPool])
async def dex_pools(db: SqliteClient = Depends(get_db), limit: int = Query(500, ge=1, le=20000)):
    """DEX pair pools (dex<->cex radar), volume-1d descending, unknown volume last.

    le=20000 deliberately exceeds the table size (~10k rows): a top-N-by-volume cut
    hides the smaller DEXes entirely (measured: top-500 = 19 of 97 DEXes; top-4000
    = 43) — Paul's 11-jun report. The UI fetches everything and filters client-side."""
    rows = await db.fetch_all("""
        SELECT pool_id, chain, project, symbol, pool_type, fee_pct, tvl_usd,
               volume_1d, volume_7d, apy_base, cex_match, source, updated_at
        FROM dex_pools_snapshot
        ORDER BY volume_1d DESC NULLS LAST
        LIMIT ?
    """, (limit,))
    # per-leg Binance flags computed on read from the cached asset lists (fail-open:
    # missing cache -> empty sets -> every flag None, renders '?')
    try:
        bw = json.loads(Path(settings.BINANCE_WITHDRAW_CACHE).read_text())
    except Exception:
        bw = {}
    spot, fut = set(bw.get("spot") or []), set(bw.get("futures") or [])
    wd = set(bw.get("coins") or [])
    try:
        dexcfg = load_dex_types()
    except Exception:
        dexcfg = {}
    wrap = dexcfg.get("wrapper_map") or {}
    # protocol-constant fees for fixed-fee AMM forks (uniswap-v2 0.3%…) — applied on
    # read and flagged, never stored; variable-fee DEXes stay None (never guessed)
    default_fee = dexcfg.get("default_fee_by_project") or {}
    try:
        dexfee = load_dex_fee_abi()
    except Exception:
        dexfee = {}
    dyn_families = set(dexfee.get("dynamic_families") or [])
    fam_by_proj = dexfee.get("family_by_project") or {}
    return [DexPool(pool_id=r[0], chain=r[1], project=r[2], symbol=r[3], pool_type=r[4],
                    fee_pct=(r[5] if r[5] is not None else default_fee.get(r[2])),
                    fee_is_default=(r[5] is None and r[2] in default_fee),
                    fee_is_dynamic=(fam_by_proj.get(r[2]) in dyn_families),
                    tvl_usd=r[6], volume_1d=r[7], volume_7d=r[8],
                    apy_base=r[9], cex_match=r[10],
                    legs=[DexPoolLeg(**l) for l in cex_legs(r[3], spot, fut, wd, wrap)],
                    source=r[11], updated_at=r[12]) for r in rows]


@router.get("/dex/protocol-volumes")
async def dex_protocol_volumes() -> dict:
    """Protocol-level volume per dex project (DefiLlama overview), shape
    {project: {"d1": 24h, "d7": 7d}} — the grouped view's fallback where
    per-pool volume is unavailable. {} when cache absent."""
    try:
        return json.loads(Path(settings.DEX_PROTOCOL_VOLUMES_CACHE).read_text())
    except Exception:
        return {}


@router.get("/pools/{pool_id}/history", response_model=list[PoolHistoryPoint])
async def pool_history(pool_id: str, db: SqliteClient = Depends(get_db),
                       d: int = Query(30, ge=1, le=365)):
    since = int(time.time()) - d * 86400
    rows = await db.fetch_all("""
        SELECT ts, source, supply_apy_base, supply_apy_reward,
               borrow_apr_base, borrow_apr_reward, tvl_usd, utilization
        FROM pools_history
        WHERE pool_id = ? AND ts >= ?
        ORDER BY ts
    """, (pool_id, since))
    return [PoolHistoryPoint(
        ts=r[0], source=r[1],
        supply_apy_base=r[2], supply_apy_reward=r[3],
        borrow_apr_base=r[4], borrow_apr_reward=r[5],
        tvl_usd=r[6], utilization=r[7],
    ) for r in rows]


@router.get("/pools/snapshot", response_model=PoolsSnapshotPage)
async def pools_snapshot(db: SqliteClient = Depends(get_db),
                         offset: int = Query(0, ge=0),
                         limit: int = Query(100, ge=1, le=500)):
    """Paginated list of in-scope (active) pools."""
    total_row = await db.fetch_one("SELECT COUNT(*) FROM pools_snapshot WHERE status='active'")
    total = total_row[0] if total_row else 0
    rows = await db.fetch_all("""
        SELECT pool_id, chain, project, symbol, tvl_usd,
               supply_apy_base, supply_apy_reward,
               borrow_apr_base, borrow_apr_reward,
               quality_flag, lav_uncertain
        FROM pools_snapshot
        WHERE status='active'
        ORDER BY tvl_usd DESC
        LIMIT ? OFFSET ?
    """, (limit, offset))
    items = [PoolSummary(
        pool_id=r[0], chain=r[1], project=r[2], symbol=r[3],
        tvl_usd=r[4], supply_apy_base=r[5], supply_apy_reward=r[6],
        borrow_apr_base=r[7], borrow_apr_reward=r[8],
        quality_flag=r[9], lav_uncertain=r[10],
    ) for r in rows]
    return PoolsSnapshotPage(total=total, offset=offset, limit=limit, items=items)


@router.get("/rewards/coverage", response_model=RewardsCoverageResponse)
async def rewards_coverage(db: SqliteClient = Depends(get_db)):
    """Coverage stats: LAV classification + Merkl rebate footprint."""
    n_active = (await db.fetch_one(
        "SELECT COUNT(*) FROM pools_snapshot WHERE status='active'"
    ))[0]
    n_classified = (await db.fetch_one(
        "SELECT COUNT(*) FROM pools_snapshot WHERE status='active' AND lav_uncertain=0"
    ))[0]
    n_merkl = (await db.fetch_one(
        "SELECT COUNT(*) FROM pools_snapshot WHERE status='active' AND reward_source='merkl'"
    ))[0]
    n_reward = (await db.fetch_one(
        "SELECT COUNT(*) FROM pools_snapshot WHERE status='active' AND supply_apy_reward > 0"
    ))[0]
    pct = (n_classified / n_active) if n_active else None
    return RewardsCoverageResponse(
        pools_in_scope=n_active,
        pools_with_classified_reward=n_classified,
        lav_coverage_pct=pct,
        pools_with_merkl_borrow_rebate=n_merkl,
        reward_active_pools=n_reward,
    )


@router.get("/chains/summary", response_model=list[ChainSummary])
async def chains_summary(db: SqliteClient = Depends(get_db)):
    """Per-chain aggregate from rate_aggregates 30d window.

    Joins rate_aggregates with pools_snapshot to get per-pool chain, averages
    across pools per chain. Pools without a 30d aggregate are excluded.
    """
    rows = await db.fetch_all("""
        SELECT ps.chain,
               COUNT(*) AS n,
               AVG(ra.supply_apy_effective_avg) AS avg_supply,
               AVG(ra.borrow_apr_effective_avg) AS avg_borrow
        FROM rate_aggregates ra
        JOIN pools_snapshot ps ON ps.pool_id = ra.pool_id
        WHERE ra.window='30d' AND ps.status='active'
        GROUP BY ps.chain
        ORDER BY n DESC
    """)
    out = []
    for chain, n, sup, bor in rows:
        spread = (sup - bor) if (sup is not None and bor is not None) else None
        out.append(ChainSummary(
            chain=chain, pool_count=n,
            avg_supply_apy_effective=sup,
            avg_borrow_apr_effective=bor,
            avg_spread=spread,
        ))
    return out


@router.get("/strategy/history", response_model=list[StrategyHistoryPoint])
async def strategy_history(db: SqliteClient = Depends(get_db),
                           d: int = Query(30, ge=1, le=365)):
    since = int(time.time()) - d * 86400
    rows = await db.fetch_all(
        "SELECT ts, best_passive_apy, best_loop_spread, best_crosschain_spread, reward_active_pools "
        "FROM strategy_history WHERE ts >= ? ORDER BY ts", (since,))
    return [StrategyHistoryPoint(
        ts=r[0], best_passive_apy=r[1], best_loop_spread=r[2],
        best_crosschain_spread=r[3], reward_active_pools=r[4],
    ) for r in rows]
