"""Ingestor: orchestrates the 60-min pipeline (spec Section 6).

  fetch DefiLlama supply+borrow (parallel)  -->  JOIN by UUID
  fetch Merkl BORROW opps (parallel)        -->  overlay rebates
  filter (TVL, stables, chain blacklist)
  validate (quality_flag)
  apply_snapshot -> aggregator
"""
import asyncio
import json
import logging
import re
import time
from pathlib import Path

from config.config import settings, load_chains, load_stable_symbols, load_projects, normalize_symbol, asset_class, load_binance_networks, load_asset_classes, load_aci_chains, load_gas_config, load_dex_types, load_gt_source, load_dex_fee_abi
from db.sqlite_client import SqliteClient
from sources.defillama.client import DefiLlamaClient, join_supply_borrow
from sources.merkl.client import MerklClient
from sources.aci.client import AciClient
from sources.aci.parse import parse_merit_aprs
from sources.binance.client import BinanceClient
from sources.binance.withdraw import build_withdrawable_chains, build_deposit_chains, build_withdraw_fees, build_withdraw_mins, build_coin_set
from sources.gas.client import GasClient
from services.rewards.merkl_match import build_rebate_lookup, build_lend_lookup, overlay_rebates
from services.rewards.supply_incentives import overlay_supply_incentives
from services.pools.validators import classify_pool
from services.rewards.lav import is_token_known
from services.dex.classify import classify_pool_type, parse_fee_pct, cex_match, family_covered, resolve_protocol_volumes
from sources.geckoterminal.client import GeckoTerminalClient, RateLimited
from sources.geckoterminal.parse import parse_gt_pool
from services.pools.snapshot import apply_snapshot
from services.pools.aggregator import compute_aggregates
from services.routes.analyzer import rank_passive_supply, enumerate_same_chain_loops, cross_chain_carry
from sources.onchain.client import OnchainClient
from services.dex.fee_addr import resolve_pool_address


log = logging.getLogger("codee.ingestor")

GT_SLEEP_S = None       # None -> use gt_source.json throttle_s; tests pin 0
GT_BACKOFF_S = 65       # sleep after a 429 before the single retry; tests pin 0
GT_TIME_BUDGET_S = 900  # wall-clock cap for the whole GT crawl — a sustained 429
                        # storm (65s per page) must delay, not devour, the tick;
                        # partial rows collected before the deadline are still written
GT_OHLCV_TOP_N = 150    # GT pools API has no 7d window; per tick enrich up to N pools
                        # from OHLCV/day (1 call each) — uncovered-first then biggest,
                        # with last-known-good carry forward so coverage converges and
                        # never regresses. 0 disables.
GT_OHLCV_BUDGET_S = 600  # OHLCV phase gets its OWN wall-clock budget, INDEPENDENT of
                        # the crawl's: the crawl regularly eats all of GT_TIME_BUDGET_S
                        # (429 backoffs), which used to starve OHLCV entirely (0% 7d
                        # coverage in prod, 15-jun). OHLCV is fail-open + self-throttled,
                        # so it's safe to run even after a partial crawl.
GT_OHLCV_BACKOFF_S = 20  # on an OHLCV 429, nap this long (vs the normal throttle) so the
                        # depleted per-minute quota recovers — 429s cluster once the
                        # crawl drains the window; tests pin 0.


class PoolsIngestor:
    """Orchestrates one ingestion tick or a long-running loop.

    apply_snapshot is called with the FULL filtered batch — partial batches
    would mark omitted pools as inactive (spec 2b error handling). The tick
    is fail-open: any exception in run_once is logged and the next tick still
    runs; the last good snapshot remains servable.
    """

    def __init__(self, db: SqliteClient, defillama=None, merkl=None, binance=None, aci=None, gas=None, gt=None, onchain=None):
        self.db = db
        self._defillama = defillama  # if None, use DefiLlamaClient() in run_once
        self._merkl = merkl
        self._binance = binance
        self._aci = aci
        self._gas = gas
        self._gt = gt
        self._onchain = onchain

    async def run(self) -> None:
        """Long-running loop. Sleeps SNAPSHOT_INTERVAL_MIN between ticks."""
        interval_s = settings.SNAPSHOT_INTERVAL_MIN * 60
        while True:
            try:
                await self.run_once(ts=int(time.time()))
            except Exception:
                log.exception("[Ingestor] tick failed — keeping last good snapshot")
            await asyncio.sleep(interval_s)

    async def run_once(self, ts: int) -> int:
        """Single ingestion tick. Returns count of pools persisted."""
        defillama = self._defillama or DefiLlamaClient()
        merkl = self._merkl or MerklClient()

        async with defillama, merkl:
            supply_task = asyncio.create_task(defillama.fetch_pools_supply())
            borrow_task = asyncio.create_task(defillama.fetch_pools_borrow())
            merkl_task = asyncio.create_task(merkl.fetch_borrow_opportunities())
            merkl_lend_task = asyncio.create_task(merkl.fetch_supply_opportunities())

            async def _cats_safe():
                try:
                    return await defillama.fetch_protocol_categories()
                except Exception:
                    log.exception("[Ingestor] protocol categories fetch failed (non-fatal)")
                    return {}
            cats_task = asyncio.create_task(_cats_safe())

            supply, borrow, merkl_opps, merkl_lend, categories = await asyncio.gather(
                supply_task, borrow_task, merkl_task, merkl_lend_task, cats_task)

        # ACI Merit (off-protocol Aave supply incentives) — guarded; failure is non-fatal.
        aci_map: dict = {}
        try:
            aci = self._aci or AciClient()
            async with aci:
                aci_payload = await aci.fetch_merit_aprs()
            aci_map = parse_merit_aprs(aci_payload, load_aci_chains())
        except Exception:
            log.exception("[Ingestor] ACI merit fetch failed (non-fatal)")

        # The join/overlay/filter/validate chain is pure CPU over the full feed;
        # run it off the event loop so the ingest tick doesn't block the API.
        def _transform():
            _joined = join_supply_borrow(supply, borrow)
            _rebates = build_rebate_lookup(merkl_opps)
            _overlaid = overlay_rebates(_joined, _rebates)
            _lend_lookup = build_lend_lookup(merkl_lend)
            _overlaid = overlay_supply_incentives(_overlaid, _lend_lookup, aci_map)
            _filtered = self._filter(_overlaid)
            _validated = self._validate(_filtered)
            return _validated, len(_joined), len(_rebates)

        validated, n_joined, n_rebates = await asyncio.to_thread(_transform)

        n = await apply_snapshot(self.db, validated, ts=ts)
        await compute_aggregates(self.db, now_ts=ts)

        # Record best spread per strategy for the History tab (forward-accumulating time series)
        try:
            passive = rank_passive_supply(validated)
            loops = enumerate_same_chain_loops(validated)
            xchain = cross_chain_carry(validated)
            reward_active = sum(1 for p in validated if (p.get("apyReward") or 0) > 0)
            await self.db.execute(
                "INSERT OR REPLACE INTO strategy_history "
                "(ts, best_passive_apy, best_loop_spread, best_crosschain_spread, reward_active_pools) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    ts,
                    passive[0].effective_apy if passive else None,
                    loops[0].spread if loops else None,
                    xchain[0].spread if xchain else None,
                    reward_active,
                ),
            )
        except Exception:
            log.exception("[Ingestor] strategy_history write failed (non-fatal)")

        try:
            binance = self._binance or BinanceClient()
            spot_assets, fut_assets = [], []
            async with binance:
                coins = await binance.fetch_capital_config()
                # public exchangeInfo (spot + USD-M perps) — per-leg CEX flags on the
                # DEX radar. Inner guard: an outage here must not cost the withdraw map.
                try:
                    spot_assets = await binance.fetch_spot_assets()
                    fut_assets = await binance.fetch_futures_assets()
                except Exception:
                    log.exception("[Ingestor] spot/futures exchangeInfo failed (non-fatal)")
            classes = list(load_asset_classes().keys())
            networks = load_binance_networks()
            wmap = build_withdrawable_chains(coins, networks, classes)
            dmap = build_deposit_chains(coins, networks, classes)
            fees = build_withdraw_fees(coins, networks, classes)
            mins = build_withdraw_mins(coins, networks, classes)
            cache_path = Path(settings.BINANCE_WITHDRAW_CACHE)
            prev = {}
            try:
                prev = json.loads(cache_path.read_text())
            except Exception:
                pass
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps({
                "withdraw": {k: sorted(v) for k, v in wmap.items()},
                "deposit": {k: sorted(v) for k, v in dmap.items()},
                "fees": fees,
                "mins": mins,
                "coins": build_coin_set(coins),
                # last-known-good: an empty fetch keeps the prior lists
                "spot": spot_assets or prev.get("spot") or [],
                "futures": fut_assets or prev.get("futures") or [],
            }))
        except Exception:
            log.exception("[Ingestor] binance withdraw-map fetch failed (non-fatal)")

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

        # GeckoTerminal gap-fill (source='gt') — only DEX families DefiLlama
        # doesn't cover (Paul: never double-list). Fail-open at every level.
        try:
            await self._refresh_gt_pools(ts)
        except Exception:
            log.exception("[Ingestor] GT pools refresh failed (non-fatal)")

        # On-chain fee enrichment for contract-readable pools (CL/Algebra/Curve).
        # Runs AFTER the GT crawl so the address-harvest cache exists. Fail-open.
        try:
            await self._enrich_dex_fees(ts)
        except Exception:
            log.exception("[Ingestor] on-chain fee enrich failed (non-fatal)")

        # Protocol-level DEX volumes (overview/dexs, ONE call) — grouped-view
        # fallback where the yields feed has no per-pool volume (dedust, curve,
        # orca…). Advisory display data; fail-open.
        try:
            dl2 = self._defillama or DefiLlamaClient()
            async with dl2:
                overview = await dl2.fetch_dex_volumes()
            projs = [r[0] for r in await self.db.fetch_all(
                "SELECT DISTINCT project FROM dex_pools_snapshot")]
            vols = resolve_protocol_volumes(
                overview, projs, aliases=load_dex_types().get("protocol_volume_aliases"))
            vp = Path(settings.DEX_PROTOCOL_VOLUMES_CACHE)
            vp.parent.mkdir(parents=True, exist_ok=True)
            vp.write_text(json.dumps(vols))
        except Exception:
            log.exception("[Ingestor] dex protocol volumes fetch failed (non-fatal)")

        try:
            await self._refresh_gas_cache(ts)
        except Exception:
            log.exception("[Ingestor] gas price fetch failed (non-fatal)")

        # Persist the ACI map as a JSON cache for read-time supply tagging (guarded).
        try:
            aci_cache = Path(settings.ACI_INCENTIVES_CACHE)
            aci_cache.parent.mkdir(parents=True, exist_ok=True)
            aci_cache.write_text(json.dumps({f"{c}|{s}": v for (c, s), v in aci_map.items()}))
        except Exception:
            log.exception("[Ingestor] ACI cache write failed (non-fatal)")

        # Persist protocol categories cache — ONLY when non-empty, so a failed/empty
        # fetch keeps the prior (stale) cache rather than clobbering it.
        if categories:
            try:
                cats_cache = Path(settings.PROTOCOL_CATEGORIES_CACHE)
                cats_cache.parent.mkdir(parents=True, exist_ok=True)
                cats_cache.write_text(json.dumps(categories))
            except Exception:
                log.exception("[Ingestor] categories cache write failed (non-fatal)")

        log.info("[Ingestor] ingested %d in-scope pools (of %d joined, %d merkl rebates)",
                 n, n_joined, n_rebates)
        return n

    async def _refresh_gas_cache(self, ts: int) -> None:
        """Gas + coin prices -> data/gas_prices.json. Last-known-good: a failed fetch
        never clobbers the previous cache; a missing chain carries its previous
        entry forward marked stale (read side shows the cost, flags it)."""
        gcfg = load_gas_config()
        gas = self._gas or GasClient()
        async with gas:
            wei_map = await gas.fetch_gas_prices(gcfg["rpcs"])
            ids = sorted({i for i in gcfg["native_coin"].values()} |
                         {i for i in gcfg["class_coin"].values() if i})
            coin_usd = await gas.fetch_coin_prices(ids)
        prev: dict = {}
        try:
            prev = json.loads(Path(settings.GAS_PRICES_CACHE).read_text())
        except Exception:
            pass
        chains_cfg = load_chains()["chains"]
        out_chains: dict = {}
        for chain, ccfg in chains_cfg.items():
            wei = wei_map.get(chain)
            native = coin_usd.get(gcfg["native_coin"].get(chain, ""))
            if wei is not None and native is not None:
                out_chains[chain] = {"usd_per_gas": wei * native / 1e18,
                                     "flat_usd": ccfg.get("gas_per_tx"), "stale": False}
            elif chain in prev.get("chains", {}):
                entry = dict(prev["chains"][chain])
                entry["stale"] = True
                out_chains[chain] = entry
            else:
                out_chains[chain] = {"usd_per_gas": None,
                                     "flat_usd": ccfg.get("gas_per_tx"), "stale": True}
        class_usd = {cls: (coin_usd.get(cid) if cid else 1.0)
                     for cls, cid in gcfg["class_coin"].items()}
        for cls, px in list(class_usd.items()):     # carry stale class prices forward
            if px is None:
                class_usd[cls] = prev.get("class_usd", {}).get(cls)
        gpath = Path(settings.GAS_PRICES_CACHE)
        gpath.parent.mkdir(parents=True, exist_ok=True)
        gpath.write_text(json.dumps({"fetched_at": ts, "chains": out_chains,
                                     "class_usd": class_usd}))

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
        harvested: list[dict] = []
        t0 = time.monotonic()
        deadline_hit = False
        gt = self._gt or GeckoTerminalClient(api_key=settings.CG_API_KEY)
        async with gt:
            for net_id, chain in cfg["networks"].items():
                if deadline_hit:
                    break
                for page in range(1, cfg["page_cap"] + 1):
                    if time.monotonic() - t0 > GT_TIME_BUDGET_S:
                        log.warning("[GT] time budget (%ss) exhausted — writing partial crawl",
                                    GT_TIME_BUDGET_S)
                        deadline_hit = True
                        break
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
                        harvested.append(p)
                        page_max_vol = max(page_max_vol, p["volume_1d"] or 0.0)
                        if p["tvl_usd"] < cfg["liq_floor_usd"]:
                            continue
                        if p["project"] in excluded:
                            continue
                        if family_covered(p["project"], cfg["covered_families"]):
                            continue
                        key = (chain, normalize_symbol(p["symbol"]))
                        lp = llama_pairs.get(key)
                        # punctuation-insensitive: ston.fi/stonfi, flow-x/flowx-v3
                        # all defeated the old split("-") root check (live, 12-jun)
                        _ga = re.sub(r"[^a-z0-9]", "", p["project"].lower())
                        _la = re.sub(r"[^a-z0-9]", "", lp.lower()) if lp else ""
                        if lp and (_ga[:5] == _la[:5] or _ga in _la or _la in _ga):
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
        if not rows:
            log.warning("[GT] crawl yielded no rows — keeping previous GT snapshot")
            return
        # GT's volume-sorted pagination is NOT a stable snapshot: pools shift between
        # pages while we crawl (3.5-65s gaps), so the same pool can appear on two
        # consecutive pages -> PK violation (seen live 12-jun). Keep first occurrence.
        rows = list({r[0]: r for r in reversed(rows)}.values())
        # Per-pool 7d for GT pools: the GeckoTerminal/CoinGecko API exposes NO weekly
        # volume per pool (confirmed against the full onchain doc 15-jun — every pool
        # endpoint caps at h24; only OHLCV gives multi-day). So we ACCUMULATE: keep a
        # daily-volume history table and show 7d = SUM of the last 7 days.
        rows = await self._accumulate_gt_7d(rows, ts)
        await self.db.execute("DELETE FROM dex_pools_snapshot WHERE source='gt'")
        await self.db.executemany(
            "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
            " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, source, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        from sources.geckoterminal.parse import harvest_gt_addresses
        try:
            ap = Path(settings.GT_POOL_ADDRS_CACHE)
            ap.parent.mkdir(parents=True, exist_ok=True)
            ap.write_text(json.dumps(harvest_gt_addresses(harvested)))
        except Exception:
            log.exception("[GT] address harvest persist failed (non-fatal)")

    async def _accumulate_gt_7d(self, rows: list, ts: int) -> list:
        """Maintain per-pool daily volume history and set each GT row's volume_7d to
        the sum of its last 7 days. Steady state is FREE (reuses the crawl's 24h
        volume); OHLCV is used ONLY to seed a pool's history once (it has no 7d field).

        Per tick: (1) record today's 24h for every pool; (2) seed never-seen pools
        from OHLCV (rate-limited, highest-volume first so the top of the user's list
        fills first); (3) volume_7d = SUM(last 7 days); (4) prune older days."""
        gt = self._gt or GeckoTerminalClient(api_key=settings.CG_API_KEY)
        cfg = load_gt_source()
        sleep_s = GT_SLEEP_S if GT_SLEEP_S is not None else cfg["throttle_s"]
        today = ts // 86400
        # (1) today's 24h volume for every crawled pool — free, from the crawl
        await self.db.executemany(
            "INSERT INTO dex_pool_volume_daily (pool_id, day, volume_usd) VALUES (?,?,?)"
            " ON CONFLICT(pool_id, day) DO UPDATE SET volume_usd=excluded.volume_usd",
            [(r[0], today, r[7]) for r in rows if r[7] is not None])
        # (2) seed pools we've never recorded before (only 'today' so far) from OHLCV
        have = {pid: n for pid, n in await self.db.fetch_all(
            "SELECT pool_id, COUNT(*) FROM dex_pool_volume_daily GROUP BY pool_id")}
        to_seed = sorted([r for r in rows if have.get(r[0], 0) <= 1],
                         key=lambda r: -(r[7] or 0.0))   # highest volume first
        if GT_OHLCV_TOP_N and to_seed:
            seeded, t_oh = [], time.monotonic()
            async with gt:
                for r in to_seed[:GT_OHLCV_TOP_N]:
                    if time.monotonic() - t_oh > GT_OHLCV_BUDGET_S:
                        log.warning("[GT] OHLCV seed budget (%ss) hit — %d pools seeded",
                                    GT_OHLCV_BUDGET_S, len({s[0] for s in seeded}))
                        break
                    _, net_id, addr = r[0].split(":", 2)
                    nap = sleep_s
                    try:
                        for cdl in await gt.fetch_pool_ohlcv_day(net_id, addr, limit=7):
                            try:
                                seeded.append((r[0], int(cdl[0]) // 86400, float(cdl[5])))
                            except (TypeError, ValueError, IndexError):
                                pass
                    except RateLimited:
                        nap = GT_OHLCV_BACKOFF_S   # 429s cluster once the crawl drains the quota
                    except Exception as e:
                        log.warning("[GT] OHLCV seed %s failed (%s)", r[0], e)
                    if nap:
                        await asyncio.sleep(nap)
            if seeded:
                # OR IGNORE: keep today's live h24, only fill the missing prior days
                await self.db.executemany(
                    "INSERT OR IGNORE INTO dex_pool_volume_daily (pool_id, day, volume_usd)"
                    " VALUES (?,?,?)", seeded)
        # (3) 7d = sum of whatever daily history we have so far (1–7 days), shown as
        # it accumulates: a just-seen pool starts at its 1-day volume and grows each
        # tick until the full week is present (most pools are seeded straight to 7
        # days by the OHLCV step above; the rest fill in over the following ticks).
        agg = {pid: s for pid, s in await self.db.fetch_all(
            "SELECT pool_id, SUM(volume_usd) FROM dex_pool_volume_daily"
            " WHERE day > ? GROUP BY pool_id", (today - 7,))}
        # (4) prune history older than the 7-day window
        await self.db.execute("DELETE FROM dex_pool_volume_daily WHERE day <= ?", (today - 7,))
        return [r[:8] + (agg.get(r[0]),) + r[9:] for r in rows]

    async def _refresh_dex_snapshot(self, supply: list[dict], categories: dict, ts: int) -> None:
        """DEX pair pools (category Dexes, 'A-B' symbol, TVL >= $10k) classified by
        type/fee/CEX-pairability and stored replace-per-tick.

        Reads BINANCE_WITHDRAW_CACHE (the coins list written earlier THIS tick) —
        must stay ordered after the Binance block in run_once."""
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
                cex_match(sym, coins, cfg["wrapper_map"]), "llama", ts,
            ))
        rows = await self._accumulate_dex_7d(rows, ts)
        await self.db.execute("DELETE FROM dex_pools_snapshot WHERE source='llama'")
        if rows:
            await self.db.executemany(
                "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
                " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, source, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    async def _enrich_dex_fees(self, ts: int) -> None:
        """Read the CURRENT on-chain fee for contract-readable DEX pools
        (CL/Algebra/Curve per dex_fee_abi) and store it in fee_pct. Address comes
        from the pool_id (GT rows) or the GT-crawl harvest map (llama rows).
        Fail-open: a failed eth_call carries the last-known on-chain fee forward
        via a small persistent JSON cache (DEX_ONCHAIN_FEES_CACHE). A pool never
        seen successfully stays at — (null fee_pct). Only pools that are candidates
        this tick are kept in the cache; stale pools that dropped out naturally age off."""
        abi = load_dex_fee_abi()
        fam_by_proj = abi["family_by_project"]
        rpcs = load_gas_config()["rpcs"]
        try:
            addr_map = json.loads(Path(settings.GT_POOL_ADDRS_CACHE).read_text())
        except Exception:
            addr_map = {}
        rows = await self.db.fetch_all(
            "SELECT pool_id, chain, project, symbol FROM dex_pools_snapshot")
        calls = []
        for pool_id, chain, project, symbol in rows:
            fam_name = fam_by_proj.get(project)
            if not fam_name:
                continue
            addr = resolve_pool_address(pool_id, chain, project, symbol, addr_map)
            if not addr:
                continue
            calls.append({"pool_id": pool_id, "chain": chain, "address": addr,
                          "fam": abi["families"][fam_name]})
        if not calls:
            return
        client = self._onchain or OnchainClient()
        async with client:
            fees = await client.fetch_fees(rpcs, calls)
        # Load prior cache — carry forward any fee we got on a previous tick but
        # failed to read this tick (RPC down / address unresolved).
        try:
            prior = json.loads(Path(settings.DEX_ONCHAIN_FEES_CACHE).read_text())
        except Exception:
            prior = {}
        effective: dict = {}
        for c in calls:
            pid = c["pool_id"]
            fee = fees.get(pid)
            if fee is None:
                fee = prior.get(pid)    # carry forward last-known-good
            if fee is not None:
                effective[pid] = fee
        for pool_id, fee in effective.items():
            await self.db.execute(
                "UPDATE dex_pools_snapshot SET fee_pct=? WHERE pool_id=?",
                (fee, pool_id))
        # Persist only current-candidate fees (stale pools that left the snapshot
        # naturally drop; we do NOT merge the full old cache forward).
        try:
            cache_path = Path(settings.DEX_ONCHAIN_FEES_CACHE)
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(effective))
        except Exception:
            pass
        fresh = len(fees)
        carried = len(effective) - fresh
        log.info("[Ingestor] on-chain fee enrich: %d fresh + %d carried / %d candidates (ts=%d)",
                 fresh, carried, len(calls), ts)

    async def _accumulate_dex_7d(self, rows: list, ts: int) -> list:
        """DefiLlama dex pools: keep the same daily-volume history as GT and fall back
        to an accumulated 7d where DefiLlama provides none (e.g. EVERY uniswap-v4 pool
        — the feed carries volumeUsd1d but no volumeUsd7d). DefiLlama's own 7d wins
        when present (it's a complete week); otherwise 7d = SUM of the days recorded so
        far, growing each tick. No OHLCV seed (llama pools have no GT pool-address)."""
        today = ts // 86400
        # (1) record today's 24h for every llama dex pool — free, from the feed
        await self.db.executemany(
            "INSERT INTO dex_pool_volume_daily (pool_id, day, volume_usd) VALUES (?,?,?)"
            " ON CONFLICT(pool_id, day) DO UPDATE SET volume_usd=excluded.volume_usd",
            [(r[0], today, r[7]) for r in rows if r[7] is not None])
        # (2) accumulated sum of the days on hand — used only where DefiLlama has no 7d
        agg = {pid: s for pid, s in await self.db.fetch_all(
            "SELECT pool_id, SUM(volume_usd) FROM dex_pool_volume_daily"
            " WHERE day > ? GROUP BY pool_id", (today - 7,))}
        # (3) prune history older than the 7-day window
        await self.db.execute("DELETE FROM dex_pool_volume_daily WHERE day <= ?", (today - 7,))
        # (4) DefiLlama's complete 7d (r[8]) wins; else the accumulated partial
        return [r[:8] + ((r[8] if r[8] is not None else agg.get(r[0])),) + r[9:] for r in rows]

    def _filter(self, pools: list[dict]) -> list[dict]:
        """Apply scope filters: TVL, stable symbol, chain not blacklisted (default: nothing blacklisted)."""
        stables = load_stable_symbols()
        chains_cfg = load_chains()["chains"]
        excluded = {c for c, payload in chains_cfg.items() if payload.get("excluded")}
        min_tvl = settings.MIN_TVL_USD
        out = []
        for p in pools:
            sym = normalize_symbol(p.get("symbol"))   # folds USD₮ -> USDT etc.
            if sym not in stables and asset_class(p.get("symbol")) is None:
                continue
            if (p.get("tvlUsd") or 0) < min_tvl:
                continue
            if p.get("chain") in excluded:
                continue
            out.append(p)
        return out

    def _validate(self, pools: list[dict]) -> list[dict]:
        projects = load_projects()
        out = []
        for p in pools:
            flag = classify_pool(p)
            p2 = dict(p)
            p2["quality_flag"] = flag.value
            # overlay_rebates sets reward_source_borrow; snapshot reads reward_source
            if "reward_source_borrow" in p2 and "reward_source" not in p2:
                p2["reward_source"] = p2["reward_source_borrow"]

            # Set lav_uncertain=1 if the pool's primary reward token isn't in our LAV config.
            # This happens for new/unclassified protocols — we still discount conservatively (bucket B default)
            # but the flag tells the dashboard to render "B?" instead of "B".
            proj = projects.get(p2.get("project") or "")
            reward_token = (proj or {}).get("primary_reward")
            p2["lav_uncertain"] = 0 if is_token_known(reward_token) else 1

            out.append(p2)
        return out
