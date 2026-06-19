import pytest
from db.sqlite_client import SqliteClient
from scripts.backfill_strategy_history import main as backfill_main


_DAY = 86400
DAY_A = 30 * _DAY     # a UTC-midnight day boundary
DAY_B = 31 * _DAY


@pytest.fixture
async def db(tmp_path):
    c = SqliteClient(db_path=str(tmp_path / "sh.db"))
    await c.connect()
    await c.apply_migrations()
    yield c
    await c.close()


async def test_backfill_reconstructs_best_passive_per_day(db):
    """Points at different HOURS of the same day bucket to that day; the daily
    value is the max effective supply across all pools that day."""
    await db.execute("INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, updated_at) VALUES ('p1','BSC','aave-v3','USDC',1e7,1)")
    await db.execute("INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, updated_at) VALUES ('p2','BSC','aave-v3','USDT',1e7,1)")
    # Day A — two pools at different hours: p1 5% @ +3600, p2 8% @ +7200 -> best 8
    await db.execute(f"INSERT INTO pools_history (pool_id, ts, source, supply_apy_base, supply_apy_reward) VALUES ('p1',{DAY_A+3600},'chart_daily',5.0,0.0)")
    await db.execute(f"INSERT INTO pools_history (pool_id, ts, source, supply_apy_base, supply_apy_reward) VALUES ('p2',{DAY_A+7200},'chart_daily',8.0,0.0)")
    # Day B — p1 12% @ +3600, p2 3% @ +7200 -> best 12
    await db.execute(f"INSERT INTO pools_history (pool_id, ts, source, supply_apy_base, supply_apy_reward) VALUES ('p1',{DAY_B+3600},'chart_daily',12.0,0.0)")
    await db.execute(f"INSERT INTO pools_history (pool_id, ts, source, supply_apy_base, supply_apy_reward) VALUES ('p2',{DAY_B+7200},'chart_daily',3.0,0.0)")

    await backfill_main(db=db)

    rows = await db.fetch_all("SELECT ts, best_passive_apy FROM strategy_history ORDER BY ts")
    # bucketed to the two day boundaries, max per day
    assert rows == [(DAY_A, 8.0), (DAY_B, 12.0)]


async def test_backfill_preserves_existing_columns_on_conflict(db):
    """A forward tick wrote a full row at the day boundary; backfilling that day
    updates only best_passive_apy and preserves loop_spread + reward_active."""
    await db.execute(
        f"INSERT INTO strategy_history (ts, best_passive_apy, best_loop_spread, reward_active_pools) VALUES ({DAY_A}, 1.0, 2.5, 7)")
    await db.execute("INSERT INTO pools_snapshot (pool_id, chain, project, symbol, tvl_usd, updated_at) VALUES ('p1','BSC','aave-v3','USDC',1e7,1)")
    # chart point at a different hour of DAY_A -> buckets to DAY_A -> conflicts with the forward row
    await db.execute(f"INSERT INTO pools_history (pool_id, ts, source, supply_apy_base, supply_apy_reward) VALUES ('p1',{DAY_A+5000},'chart_daily',9.0,0.0)")

    await backfill_main(db=db)

    row = await db.fetch_one("SELECT best_passive_apy, best_loop_spread, reward_active_pools FROM strategy_history WHERE ts=?", (DAY_A,))
    assert row == (9.0, 2.5, 7)
