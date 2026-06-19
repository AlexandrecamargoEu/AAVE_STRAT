import pytest
from fastapi import FastAPI
from httpx import AsyncClient, ASGITransport

from db.sqlite_client import SqliteClient
from services.api.router import router, set_db


@pytest.fixture
async def app(tmp_path):
    db = SqliteClient(db_path=str(tmp_path / "api.db"))
    await db.connect()
    await db.apply_migrations()
    set_db(db)
    app_ = FastAPI()
    app_.include_router(router)
    yield app_, db
    await db.close()


async def test_health_warming_up_when_empty(app):
    app_, _db = app
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "warming_up"
    assert body["last_snapshot_at"] is None


async def test_health_ok_after_insertion(app):
    app_, db = app
    import time
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, updated_at)
           VALUES (?, 'BSC', 'aave-v3', 'USDC', 1e7, ?)""",
        ("u1", int(time.time())),
    )
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/health")
    body = resp.json()
    assert body["status"] == "ok"
    assert body["pool_count_in_scope"] == 1
    assert body["stale"] is False


async def test_passive_endpoint_returns_ranked(app):
    app_, db = app
    import time
    now = int(time.time())
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd,
           supply_apy_base, supply_apy_reward, updated_at)
           VALUES (?, 'BSC', 'aave-v3', 'USDC', 1e7, 5.0, 0.0, ?)""",
        ("u1", now),
    )
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd,
           supply_apy_base, supply_apy_reward, updated_at)
           VALUES (?, 'Base', 'yearn', 'USDC', 1e7, 15.0, 0.0, ?)""",
        ("u2", now),
    )
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/routes/passive")
    body = resp.json()
    assert body[0]["symbol"] == "USDC"
    assert body[0]["project"] == "yearn"
    assert body[0]["effective_apy"] == 15.0


async def test_passive_surfaces_reward_uncertain_flag(app):
    """A pool tagged reward_source='merkl_uncertain' (unattributable Merkl vault)
    must surface reward_uncertain=True so the dashboard can flag it for review."""
    app_, db = app
    import time
    now = int(time.time())
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd,
           supply_apy_base, supply_apy_reward, reward_source, updated_at)
           VALUES (?, 'Ethereum', 'morpho-blue', 'USDC', 1e7, 3.0, 0.0, 'merkl_uncertain', ?)""",
        ("u1", now),
    )
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd,
           supply_apy_base, supply_apy_reward, reward_source, updated_at)
           VALUES (?, 'BSC', 'aave-v3', 'USDC', 1e7, 5.0, 0.0, 'defillama', ?)""",
        ("u2", now),
    )
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/routes/passive")
    body = resp.json()
    by_proj = {r["project"]: r for r in body}
    assert by_proj["morpho-blue"]["reward_uncertain"] is True
    assert by_proj["aave-v3"]["reward_uncertain"] is False


async def test_invalid_query_param_returns_422(app):
    app_, _ = app
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/routes/passive?limit=invalid")
    assert resp.status_code == 422


async def test_health_includes_new_fields(app):
    """Gap 5: HealthResponse now includes pool_count_total, lav_coverage_pct, last_error."""
    app_, db = app
    import time
    now = int(time.time())
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, lav_uncertain, updated_at)
           VALUES (?, 'BSC', 'aave-v3', 'USDC', 1e7, 0, ?)""",
        ("u1", now),
    )
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, lav_uncertain, updated_at, status)
           VALUES (?, 'BSC', 'unknown', 'USDT', 1e7, 1, ?, 'inactive')""",
        ("u2", now),
    )
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/health")
    body = resp.json()
    assert body["pool_count_total"] == 2          # active + inactive
    assert body["pool_count_in_scope"] == 1        # only active
    # 1 active pool, lav_uncertain=0 -> 100% coverage
    assert body["lav_coverage_pct"] == 1.0
    assert body["last_error"] is None


async def test_pools_snapshot_endpoint_paginates(app):
    app_, db = app
    import time
    now = int(time.time())
    for i in range(5):
        await db.execute(
            """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, updated_at)
               VALUES (?, 'BSC', 'aave-v3', 'USDC', ?, ?)""",
            (f"p{i}", (5 - i) * 1e6, now),
        )
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/pools/snapshot?limit=3&offset=1")
    body = resp.json()
    assert body["total"] == 5
    assert body["offset"] == 1
    assert body["limit"] == 3
    assert len(body["items"]) == 3
    # Sorted by TVL desc — first page item is p1 (2nd-highest TVL)
    assert body["items"][0]["pool_id"] == "p1"


async def test_rewards_coverage_endpoint(app):
    app_, db = app
    import time
    now = int(time.time())
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, lav_uncertain, supply_apy_reward, reward_source, updated_at)
           VALUES (?, 'BSC', 'aave-v3', 'USDC', 1e7, 0, 1.5, 'defillama', ?)""",
        ("a", now),
    )
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, lav_uncertain, supply_apy_reward, reward_source, updated_at)
           VALUES (?, 'Mantle', 'aave-v3', 'USDC', 1e7, 0, 0, 'merkl', ?)""",
        ("b", now),
    )
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, lav_uncertain, supply_apy_reward, reward_source, updated_at)
           VALUES (?, 'Sui', 'unknown', 'USDT', 1e7, 1, 0, 'defillama', ?)""",
        ("c", now),
    )
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/rewards/coverage")
    body = resp.json()
    assert body["pools_in_scope"] == 3
    assert body["pools_with_classified_reward"] == 2   # a and b have lav_uncertain=0
    assert body["pools_with_merkl_borrow_rebate"] == 1 # only b
    assert body["reward_active_pools"] == 1            # only a has supply_apy_reward > 0
    assert body["lav_coverage_pct"] == pytest.approx(2 / 3)


async def test_crosschain_endpoint_includes_available_liquidity(app):
    """GET /routes/crosschain exposes available_liquidity_usd = min(supply tvl, borrow tvl)."""
    app_, db = app
    import time
    now = int(time.time())
    # Canto: high supply rate, has borrow side; tvl_usd 2e6
    await db.execute(
        """INSERT INTO pools_snapshot
           (pool_id, chain, project, symbol, tvl_usd,
            supply_apy_base, supply_apy_reward,
            borrow_apr_base, borrow_apr_reward,
            updated_at)
           VALUES (?, 'Canto', 'canto-lending', 'USDC', 2000000,
                   13.5, 0.0, 15.0, NULL, ?)""",
        ("canto-usdc", now),
    )
    # Cronos: cheap borrow; tvl_usd 3e5
    await db.execute(
        """INSERT INTO pools_snapshot
           (pool_id, chain, project, symbol, tvl_usd,
            supply_apy_base, supply_apy_reward,
            borrow_apr_base, borrow_apr_reward,
            updated_at)
           VALUES (?, 'Cronos', 'tectonic', 'USDC', 300000,
                   2.0, 0.0, 0.5, NULL, ?)""",
        ("cronos-usdc", now),
    )
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/routes/crosschain")
    assert resp.status_code == 200
    body = resp.json()
    usdc = next(r for r in body if r["symbol"] == "USDC")
    assert usdc["available_liquidity_usd"] == pytest.approx(3e5)


async def test_passive_route_includes_entry_asset_classes(app):
    app_, db = app
    import time
    now = int(time.time())
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd,
           supply_apy_base, updated_at) VALUES (?, 'Arbitrum', 'aave-v3', 'WETH', 5e6, 2.0, ?)""",
        ("e1", now))
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd,
           supply_apy_base, updated_at) VALUES (?, 'BSC', 'aave-v3', 'DAI', 5e6, 3.0, ?)""",
        ("d1", now))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/routes/passive")
    body = resp.json()
    weth = next(r for r in body if r["symbol"] == "WETH")
    dai = next(r for r in body if r["symbol"] == "DAI")
    assert weth["entry_asset_classes"] == ["ETH"]
    assert dai["entry_asset_classes"] == []   # DAI is not a starting-capital class


async def test_passive_route_binance_withdrawable_flag(app, tmp_path, monkeypatch):
    app_, db = app
    import time, json as _json
    from config.config import settings
    cache = tmp_path / "bw.json"
    cache.write_text(_json.dumps({"ETH": ["Arbitrum"], "USDC": [], "USDT": [], "BTC": []}))
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(cache), raising=False)
    now = int(time.time())
    await db.execute("""INSERT INTO pools_snapshot (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
                        VALUES ('e1','Arbitrum','aave-v3','WETH',5e6,2.0,?)""", (now,))
    await db.execute("""INSERT INTO pools_snapshot (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
                        VALUES ('e2','Sonic','aave-v3','WETH',5e6,2.0,?)""", (now,))
    await db.execute("""INSERT INTO pools_snapshot (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
                        VALUES ('d1','BSC','aave-v3','DAI',5e6,3.0,?)""", (now,))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        body = (await ac.get("/api/codee/routes/passive")).json()
    eth_arb = next(r for r in body if r["chain"] == "Arbitrum" and r["symbol"] == "WETH")
    eth_sonic = next(r for r in body if r["chain"] == "Sonic" and r["symbol"] == "WETH")
    dai = next(r for r in body if r["symbol"] == "DAI")
    assert eth_arb["binance_withdrawable"] is True     # ETH withdrawable to Arbitrum
    assert eth_sonic["binance_withdrawable"] is False  # ETH not withdrawable to Sonic
    assert dai["binance_withdrawable"] is None         # DAI is not a class


async def test_binance_withdrawable_none_when_map_all_empty(app, tmp_path, monkeypatch):
    """No-creds degrade: an all-empty cache must yield None (not False) — nothing hidden."""
    app_, db = app
    import time, json as _json
    from config.config import settings
    cache = tmp_path / "bw_empty.json"
    cache.write_text(_json.dumps({"USDC": [], "USDT": [], "ETH": [], "BTC": []}))
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(cache), raising=False)
    now = int(time.time())
    await db.execute("""INSERT INTO pools_snapshot (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
                        VALUES ('e1','Arbitrum','aave-v3','WETH',5e6,2.0,?)""", (now,))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        body = (await ac.get("/api/codee/routes/passive")).json()
    weth = next(r for r in body if r["symbol"] == "WETH")
    assert weth["binance_withdrawable"] is None


async def test_chains_summary_endpoint(app):
    app_, db = app
    import time
    now = int(time.time())
    # Seed: 2 pools with a 30d aggregate each
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, updated_at)
           VALUES (?, 'BSC', 'aave-v3', 'USDC', 1e7, ?)""",
        ("a", now),
    )
    await db.execute(
        """INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, updated_at)
           VALUES (?, 'BSC', 'venus', 'USDT', 1e7, ?)""",
        ("b", now),
    )
    await db.execute(
        """INSERT INTO rate_aggregates (pool_id, window, supply_apy_effective_avg, borrow_apr_effective_avg, sample_count, computed_at)
           VALUES (?, '30d', 5.0, 3.0, 30, ?)""",
        ("a", now),
    )
    await db.execute(
        """INSERT INTO rate_aggregates (pool_id, window, supply_apy_effective_avg, borrow_apr_effective_avg, sample_count, computed_at)
           VALUES (?, '30d', 7.0, 4.0, 30, ?)""",
        ("b", now),
    )
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/chains/summary")
    body = resp.json()
    assert len(body) == 1
    bsc = body[0]
    assert bsc["chain"] == "BSC"
    assert bsc["pool_count"] == 2
    assert bsc["avg_supply_apy_effective"] == pytest.approx(6.0)
    assert bsc["avg_borrow_apr_effective"] == pytest.approx(3.5)
    assert bsc["avg_spread"] == pytest.approx(2.5)


async def test_passive_route_incentive_conditional_from_aci_cache(app, tmp_path, monkeypatch):
    app_, db = app
    import time, json as _json
    from config.config import settings
    cache = tmp_path / "aci.json"
    cache.write_text(_json.dumps({"Celo|WETH": {"merit": 2.08, "self": 2.08},
                                  "Celo|USDC": {"merit": 1.0, "self": 0.0}}))
    monkeypatch.setattr(settings, "ACI_INCENTIVES_CACHE", str(cache), raising=False)
    now = int(time.time())
    await db.execute("""INSERT INTO pools_snapshot (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
                        VALUES ('w1','Celo','aave-v3','WETH',5e6,4.2,?)""", (now,))
    await db.execute("""INSERT INTO pools_snapshot (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
                        VALUES ('u1','Celo','aave-v3','USDC',5e6,2.6,?)""", (now,))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        body = (await ac.get("/api/codee/routes/passive")).json()
    weth = next(r for r in body if r["symbol"] == "WETH")
    usdc = next(r for r in body if r["symbol"] == "USDC")
    assert weth["incentive_conditional"] is True    # self > 0
    assert usdc["incentive_conditional"] is False   # merit only, no self


async def test_multihop_endpoint_returns_paths(app, tmp_path, monkeypatch):
    app_, db = app
    import time, json as _json
    from config.config import settings
    bw = tmp_path / "bw.json"
    bw.write_text(_json.dumps({"withdraw": {"USDC": ["ChainA"], "ETH": ["ChainB"]},
                               "deposit":  {"USDC": ["ChainA"], "ETH": ["ChainA"]}}))
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(bw), raising=False)
    monkeypatch.setattr(settings, "ACI_INCENTIVES_CACHE", str(tmp_path / "none.json"), raising=False)
    now = int(time.time())
    rows = [("a1", "ChainA", "aave-v3", "USDC", 4e6, 10.0, 4.0, 0.80),
            ("a2", "ChainA", "aave-v3", "WETH", 3e6, 0.5, 2.0, 0.80),
            ("b1", "ChainB", "aave-v3", "WETH", 2e6, 5.0, 3.0, 0.80)]
    for pid, ch, pr, sym, tvl, sup, bor, ltv in rows:
        await db.execute("""INSERT INTO pools_snapshot
            (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,borrow_apr_base,ltv,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""", (pid, ch, pr, sym, tvl, sup, bor, ltv, now))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/routes/multihop?capital=USDC")
    assert resp.status_code == 200
    body = resp.json()
    two = [r for r in body if r["hops"] == 2]
    assert two
    best = two[0]
    assert [n["chain"] for n in best["path"]] == ["ChainA", "ChainB"]
    assert best["net_apy"] == pytest.approx(12.25)
    assert best["entry_asset_classes"] == ["USDC"]
    assert best["incentive_conditional"] is False
    # v1.1: per-leg rates exposed
    assert best["path"][0]["supply_apy"] == pytest.approx(10.0)
    assert best["path"][1]["supply_apy"] == pytest.approx(5.0)
    assert len(best["borrows"]) == 1
    assert best["borrows"][0]["symbol"] == "WETH"
    assert best["borrows"][0]["borrow_apr"] == pytest.approx(2.0)


async def test_multihop_excludes_non_actionable_protocols(app, tmp_path, monkeypatch):
    app_, db = app
    import time, json as _json
    from config.config import settings
    bw = tmp_path / "bw.json"
    bw.write_text(_json.dumps({"withdraw": {"USDC": ["ChainA", "ChainB"]},
                               "deposit":  {"USDC": ["ChainA"]}}))
    cats = tmp_path / "cats.json"
    cats.write_text(_json.dumps({"aave-v3": "Lending", "peapods-finance": "Yield"}))
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(bw), raising=False)
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(cats), raising=False)
    monkeypatch.setattr(settings, "ACI_INCENTIVES_CACHE", str(tmp_path / "none.json"), raising=False)
    now = int(time.time())
    rows = [("a1", "ChainA", "aave-v3", "USDC", 4e6, 3.0, 2.0, 0.80),
            ("x1", "ChainB", "peapods-finance", "USDC", 1e5, 507.0, None, None)]
    for pid, ch, pr, sym, tvl, sup, bor, ltv in rows:
        await db.execute("""INSERT INTO pools_snapshot
            (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,borrow_apr_base,ltv,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""", (pid, ch, pr, sym, tvl, sup, bor, ltv, now))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        body = (await ac.get("/api/codee/routes/multihop")).json()
    projects = {n["project"] for r in body for n in r["path"]}
    assert "peapods-finance" not in projects       # junk never enters the graph
    assert "aave-v3" in projects                   # real lender does


async def test_crosschain_filters_non_actionable(app, tmp_path, monkeypatch):
    """Paul 12-jun: '9000% spread on the cross-chain tab' — junk non-lending supply
    APYs (peapods 507%/9000%) leaked into cross_chain_carry because only passive/
    multihop applied the T2 actionable rule. Route views filter server-side."""
    app_, db = app
    import time, json as _json
    from config.config import settings
    cats = tmp_path / "cats.json"
    cats.write_text(_json.dumps({"aave-v3": "Lending", "peapods-finance": "Yield"}))
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(cats), raising=False)
    now = int(time.time())
    rows = [("a1", "ChainA", "aave-v3", "USDC", 4e6, 5.0, 4.0, 0.80),
            ("a2", "ChainB", "aave-v3", "USDC", 4e6, 1.0, 1.0, 0.80),
            ("x1", "Sonic", "peapods-finance", "USDC", 1e5, 9000.0, 2.0, 0.50)]
    for pid, ch, pr, sym, tvl, sup, bor, ltv in rows:
        await db.execute("""INSERT INTO pools_snapshot
            (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,borrow_apr_base,ltv,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""", (pid, ch, pr, sym, tvl, sup, bor, ltv, now))
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://test") as ac:
        body = (await ac.get("/api/codee/routes/crosschain")).json()
    assert body, "real aave-aave carry must survive"
    projs = {r["supply_project"] for r in body} | {r["borrow_project"] for r in body}
    assert "peapods-finance" not in projs          # junk filtered server-side
    assert max(r["spread"] for r in body) < 100    # no four-digit ghost spreads


async def test_loops_filter_non_actionable(app, tmp_path, monkeypatch):
    """Same T2 rule for same-chain loops: a junk platform must not form loop legs."""
    app_, db = app
    import time, json as _json
    from config.config import settings
    cats = tmp_path / "cats.json"
    cats.write_text(_json.dumps({"aave-v3": "Lending", "venus-core-pool": "Lending",
                                 "peapods-finance": "Yield"}))
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(cats), raising=False)
    now = int(time.time())
    rows = [("l1", "BSC", "aave-v3", "USDC", 4e6, 6.0, 2.0, 0.80),
            ("l2", "BSC", "aave-v3", "USDT", 4e6, 5.5, 2.5, 0.80),
            ("l3", "BSC", "venus-core-pool", "USDC", 4e6, 5.0, 1.5, 0.75),
            ("l4", "BSC", "venus-core-pool", "USDT", 4e6, 4.5, 1.0, 0.75),
            ("l5", "BSC", "peapods-finance", "USDC", 1e5, 9000.0, 1.0, 0.50),
            ("l6", "BSC", "peapods-finance", "USDT", 1e5, 8000.0, 1.0, 0.50)]
    for pid, ch, pr, sym, tvl, sup, bor, ltv in rows:
        await db.execute("""INSERT INTO pools_snapshot
            (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,borrow_apr_base,ltv,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""", (pid, ch, pr, sym, tvl, sup, bor, ltv, now))
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://test") as ac:
        body = (await ac.get("/api/codee/routes/loops")).json()
    plats = {r["plat_a"] for r in body} | {r["plat_b"] for r in body}
    assert "peapods-finance" not in plats
    assert "aave-v3" in plats and "venus-core-pool" in plats


async def test_passive_routes_carry_actionable_flag(app, tmp_path, monkeypatch):
    app_, db = app
    import time, json as _json
    from config.config import settings
    cats = tmp_path / "cats.json"
    cats.write_text(_json.dumps({"aave-v3": "Lending", "peapods-finance": "Yield"}))
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(cats), raising=False)
    now = int(time.time())
    await db.execute("""INSERT INTO pools_snapshot (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
                        VALUES ('a1','Ethereum','aave-v3','USDC',5e6,3.0,?)""", (now,))
    await db.execute("""INSERT INTO pools_snapshot (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
                        VALUES ('x1','Sonic','peapods-finance','USDC',1e5,507.0,?)""", (now,))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        body = (await ac.get("/api/codee/routes/passive")).json()
    aave = next(r for r in body if r["project"] == "aave-v3")
    pea = next(r for r in body if r["project"] == "peapods-finance")
    assert aave["actionable"] is True
    assert pea["actionable"] is False


async def test_missing_categories_cache_fails_open(app, tmp_path, monkeypatch):
    app_, db = app
    import time
    from config.config import settings
    monkeypatch.setattr(settings, "PROTOCOL_CATEGORIES_CACHE", str(tmp_path / "absent.json"), raising=False)
    now = int(time.time())
    await db.execute("""INSERT INTO pools_snapshot (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
                        VALUES ('x1','Sonic','peapods-finance','USDC',1e5,507.0,?)""", (now,))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        body = (await ac.get("/api/codee/routes/passive")).json()
    assert body[0]["actionable"] is True           # fail-open: no data, no judgement


# ---------------------------------------------------------------------------
# Task 7 (mirror): cost fields on multihop + passive routes
# ---------------------------------------------------------------------------

async def test_multihop_routes_carry_cost_fields(app, tmp_path, monkeypatch):
    """Cost fields are additive; with caches present they are populated.

    Seeded universe mirrors test_multihop_endpoint_returns_paths:
      ChainA: aave-v3 USDC supply 10%, WETH borrow 2%, LTV 0.80
      ChainA: aave-v3 WETH supply 0.5%
      ChainB: aave-v3 WETH supply 5%, borrow 3%, LTV 0.80
    withdraw=USDC→ChainA, deposit=ETH→ChainA  → 2-hop path exists.

    min_capital derivation:
      USDC entry bridge: mins["USDC"]["ChainA"] * 1.0 / 1.0 = 5.0
      ETH transit to ChainA (frac = per_iter_ltv(0.80) = 0.75):
          mins["ETH"]["ChainA"] * 2000.0 / 0.75 ≈ 2.67
      max → 5.0  (USDC entry leg is binding)
    """
    import time, json as _json
    from config.config import settings
    app_, db = app
    bw = tmp_path / "bw.json"
    bw.write_text(_json.dumps({
        "withdraw": {"USDC": ["ChainA"], "ETH": ["ChainB"], "USDT": [], "BTC": []},
        "deposit":  {"USDC": ["ChainA"], "ETH": ["ChainA"], "USDT": [], "BTC": []},
        "fees": {"USDC": {"ChainA": 0.5}, "ETH": {"ChainA": 0.0001, "ChainB": 0.0001}},
        "mins": {"USDC": {"ChainA": 5.0}, "ETH": {"ChainA": 0.001, "ChainB": 0.001}},
    }))
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(bw), raising=False)
    gp = tmp_path / "gas_prices.json"
    gp.write_text(_json.dumps({"fetched_at": 1, "chains": {
        "ChainA": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False},
        "ChainB": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False}},
        "class_usd": {"USDC": 1.0, "USDT": 1.0, "ETH": 2000.0, "BTC": 65000.0}}))
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(gp), raising=False)
    monkeypatch.setattr(settings, "ACI_INCENTIVES_CACHE", str(tmp_path / "none.json"), raising=False)
    now = int(time.time())
    rows = [("a1", "ChainA", "aave-v3", "USDC", 4e6, 10.0, 4.0, 0.80),
            ("a2", "ChainA", "aave-v3", "WETH", 3e6, 0.5, 2.0, 0.80),
            ("b1", "ChainB", "aave-v3", "WETH", 2e6, 5.0, 3.0, 0.80)]
    for pid, ch, pr, sym, tvl, sup, bor, ltv in rows:
        await db.execute("""INSERT INTO pools_snapshot
            (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,borrow_apr_base,ltv,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""", (pid, ch, pr, sym, tvl, sup, bor, ltv, now))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/routes/multihop?capital=USDC")
    assert resp.status_code == 200
    routes = resp.json()
    assert routes
    r = routes[0]
    for f in ("cost_entry_usd", "cost_exit_usd", "cost_cycle_usd",
              "min_capital_usd", "cost_stale", "cost_breakdown"):
        assert f in r
    multi = [x for x in routes if x["hops"] >= 2]
    if multi:
        assert multi[0]["cost_cycle_usd"] > 0
        assert any(l["kind"] == "bridge" for l in multi[0]["cost_breakdown"])
        assert multi[0]["min_capital_usd"] == pytest.approx(5.0)


async def test_multihop_cost_none_when_caches_absent(app, tmp_path, monkeypatch):
    """No gas cache at all -> cost_stale=True but routes still listed (fail-open)."""
    import time, json as _json
    from config.config import settings
    app_, db = app
    bw = tmp_path / "bw.json"
    bw.write_text(_json.dumps({
        "withdraw": {"USDC": ["ChainA"], "ETH": ["ChainB"]},
        "deposit":  {"USDC": ["ChainA"], "ETH": ["ChainA"]},
    }))
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(bw), raising=False)
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "nope.json"), raising=False)
    monkeypatch.setattr(settings, "ACI_INCENTIVES_CACHE", str(tmp_path / "none.json"), raising=False)
    now = int(time.time())
    rows = [("a1", "ChainA", "aave-v3", "USDC", 4e6, 10.0, 4.0, 0.80),
            ("a2", "ChainA", "aave-v3", "WETH", 3e6, 0.5, 2.0, 0.80),
            ("b1", "ChainB", "aave-v3", "WETH", 2e6, 5.0, 3.0, 0.80)]
    for pid, ch, pr, sym, tvl, sup, bor, ltv in rows:
        await db.execute("""INSERT INTO pools_snapshot
            (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,borrow_apr_base,ltv,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""", (pid, ch, pr, sym, tvl, sup, bor, ltv, now))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/routes/multihop?capital=USDC")
    assert resp.status_code == 200
    routes = resp.json()
    assert routes                       # never hidden on missing cost data
    assert routes[0]["cost_stale"] is True


async def test_passive_routes_carry_cost_fields(app, tmp_path, monkeypatch):
    """cost_cycle_usd key is present on every passive route (may be None if no caches).
    Both cost caches are isolated to absent paths so cost_stale must be True."""
    import time
    from config.config import settings
    app_, db = app
    monkeypatch.setattr(settings, "GAS_PRICES_CACHE", str(tmp_path / "nope.json"), raising=False)
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "nope2.json"), raising=False)
    now = int(time.time())
    await db.execute("""INSERT INTO pools_snapshot
        (pool_id,chain,project,symbol,tvl_usd,supply_apy_base,updated_at)
        VALUES ('p1','BSC','aave-v3','USDC',5e6,8.0,?)""", (now,))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/codee/routes/passive")
    assert resp.status_code == 200
    body = resp.json()
    assert body
    assert "cost_cycle_usd" in body[0]
    assert resp.json()[0]["cost_stale"] is True


async def test_dex_pools_endpoint_sorted_by_volume_nulls_last(app):
    app_, db = app
    await db.executemany(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [("a", "Base", "uniswap-v3", "WETH-USDC", "CL", 0.05, 9e7, 1e8, 9e8, 114.4, "full", 1),
         ("b", "Solana", "raydium-amm", "SOL-USDC", "AMM", None, 5e6, 2e8, 1e9, 30.0, "full", 1),
         ("c", "Base", "uniswap-v2", "FOO-BAR", "AMM", None, 2e5, None, None, 1.0, "none", 1)])
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        resp = await cli.get("/api/codee/dex/pools")
    assert resp.status_code == 200
    rows = resp.json()
    assert [r["pool_id"] for r in rows] == ["b", "a", "c"]   # vol desc, null last
    r = rows[1]
    assert r["fee_pct"] == 0.05 and r["pool_type"] == "CL" and r["cex_match"] == "full"
    # uniswap-v2 fee None gets the protocol-constant 0.3% at read time (12-jun backfill)
    assert rows[2]["volume_1d"] is None
    assert rows[2]["fee_pct"] == 0.3 and rows[2]["fee_is_default"] is True


async def test_dex_pools_carry_source(app):
    app_, db = app
    await db.executemany(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, source, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [("a", "Base", "uniswap-v3", "WETH-USDC", "CL", 0.05, 9e7, 1e8, 9e8, 114.4, "full", "llama", 1),
         ("gt:solana:M", "Solana", "meteora", "SOL-USDC", "AMM", None, 5e6, 2e8, None, None, "full", "gt", 1)])
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        resp = await cli.get("/api/codee/dex/pools")
    rows = {r["pool_id"]: r["source"] for r in resp.json()}
    assert rows == {"a": "llama", "gt:solana:M": "gt"}


async def test_dex_pools_carry_per_leg_binance_flags(app, tmp_path, monkeypatch):
    """Each pool row carries per-leg Binance spot/futures/withdraw flags computed
    on read from the cached asset lists (Paul 12-jun: per pool, not % per platform)."""
    import json as _json
    from config.config import settings
    app_, db = app
    bw = tmp_path / "bw.json"
    bw.write_text(_json.dumps({"coins": ["ETH", "USDC"],
                               "spot": ["ETH", "USDC", "SOL"], "futures": ["ETH", "SOL"]}))
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(bw), raising=False)
    await db.execute(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, updated_at)"
        " VALUES ('a','Base','uniswap-v3','WETH-USDC','CL',0.05,9e7,1e8,9e8,114.4,'full',1)")
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        resp = await cli.get("/api/codee/dex/pools")
    legs = resp.json()[0]["legs"]
    assert legs == [{"sym": "WETH", "spot": True, "fut": True, "wd": True},
                    {"sym": "USDC", "spot": True, "fut": False, "wd": True}]
    # cache absent -> flags unknown (None), never an error
    monkeypatch.setattr(settings, "BINANCE_WITHDRAW_CACHE", str(tmp_path / "no.json"), raising=False)
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        resp = await cli.get("/api/codee/dex/pools")
    assert resp.json()[0]["legs"][0] == {"sym": "WETH", "spot": None, "fut": None, "wd": None}


async def test_dex_pools_default_fee_marked(app):
    """Pools of fixed-fee AMM forks with no per-pool fee get the protocol-constant
    fee at read time, flagged fee_is_default (UI renders '0.3%*'). Pools that DO
    carry a fee, and DEXes with variable fees, are untouched."""
    app_, db = app
    await db.executemany(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [("a", "Ethereum", "uniswap-v2", "WETH-USDC", "AMM", None, 9e7, 3e8, None, 1.0, "full", 1),
         ("b", "Base", "uniswap-v3", "WETH-USDC", "CL", 0.05, 9e7, 2e8, None, 1.0, "full", 1),
         ("c", "Solana", "orca-dex", "SOL-USDC", "CL", None, 9e7, 1e8, None, 1.0, "full", 1)])
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        resp = await cli.get("/api/codee/dex/pools")
    rows = {r["pool_id"]: r for r in resp.json()}
    assert rows["a"]["fee_pct"] == 0.3 and rows["a"]["fee_is_default"] is True
    assert rows["b"]["fee_pct"] == 0.05 and rows["b"]["fee_is_default"] is False
    assert rows["c"]["fee_pct"] is None and rows["c"]["fee_is_default"] is False


async def test_dex_pool_fee_is_dynamic_flag(app):
    """camelot-v3 (algebra family) → fee_is_dynamic True; uniswap-v2 (no family) → False."""
    app_, db = app
    await db.executemany(
        "INSERT INTO dex_pools_snapshot (pool_id, chain, project, symbol, pool_type,"
        " fee_pct, tvl_usd, volume_1d, volume_7d, apy_base, cex_match, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [("cam", "Arbitrum", "camelot-v3", "WETH-USDC", "CL", None, 9e7, 2e8, None, 1.0, "full", 1),
         ("uni", "Ethereum", "uniswap-v2", "WETH-USDC", "AMM", None, 9e7, 1e8, None, 1.0, "full", 1)])
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        rows = await cli.get("/api/codee/dex/pools")
    data = {r["project"]: r for r in rows.json()}
    assert data["camelot-v3"]["fee_is_dynamic"] is True
    assert data["uniswap-v2"]["fee_is_dynamic"] is False


async def test_dex_protocol_volumes_endpoint(app, tmp_path, monkeypatch):
    import json as _json
    from config.config import settings
    app_, db = app
    f = tmp_path / "dpv.json"
    f.write_text(_json.dumps({"dedust": 920857.0}))
    monkeypatch.setattr(settings, "DEX_PROTOCOL_VOLUMES_CACHE", str(f), raising=False)
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        resp = await cli.get("/api/codee/dex/protocol-volumes")
    assert resp.status_code == 200 and resp.json() == {"dedust": 920857.0}
    # absent cache -> {} fail-open
    monkeypatch.setattr(settings, "DEX_PROTOCOL_VOLUMES_CACHE", str(tmp_path / "nope.json"), raising=False)
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as cli:
        resp = await cli.get("/api/codee/dex/protocol-volumes")
    assert resp.json() == {}


async def test_strategy_history_endpoint(app):
    app_, db = app
    import time
    now = int(time.time())
    # one old point (outside 30d window) + two recent
    await db.execute("INSERT INTO strategy_history (ts, best_passive_apy, best_loop_spread, best_crosschain_spread, reward_active_pools) VALUES (?, 5.0, 1.0, 10.0, 70)", (now - 40*86400,))
    await db.execute("INSERT INTO strategy_history (ts, best_passive_apy, best_loop_spread, best_crosschain_spread, reward_active_pools) VALUES (?, 6.0, NULL, 11.0, 72)", (now - 5*86400,))
    await db.execute("INSERT INTO strategy_history (ts, best_passive_apy, best_loop_spread, best_crosschain_spread, reward_active_pools) VALUES (?, 7.0, 0.5, 12.0, 74)", (now - 1*86400,))
    transport = ASGITransport(app=app_)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        r = await ac.get("/api/codee/strategy/history?d=30")
    body = r.json()
    assert r.status_code == 200
    assert len(body) == 2                       # the 40d-old point is excluded
    assert body[0]["best_passive_apy"] == 6.0   # oldest-first
    assert body[1]["best_passive_apy"] == 7.0
    assert body[0]["best_loop_spread"] is None   # NULL preserved
