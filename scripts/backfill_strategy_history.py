"""Reconstruct historical best_passive_apy (per day) into strategy_history.

Passive is the only strategy backfillable: chart_daily has supply base+reward per
day; effective passive APY = best supply-effective across all pools that day. Loop
and cross-chain spreads need borrow history (absent in the source), so their
columns stay NULL for past days — they accumulate forward from the ingestor.

Run:  .venv\\Scripts\\python -m scripts.backfill_strategy_history
"""
import asyncio
import logging
from collections import defaultdict

from db.sqlite_client import SqliteClient
from services.routes.analyzer import effective_supply_apy


_FETCH = """
SELECT ph.ts, ph.supply_apy_base, ph.supply_apy_reward, ps.project
FROM pools_history ph
JOIN pools_snapshot ps ON ps.pool_id = ph.pool_id
WHERE ph.source = 'chart_daily'
"""

# Insert best_passive_apy for a ts; if a row already exists (e.g. a live tick at
# that exact ts), update only best_passive_apy and leave the other columns intact.
_UPSERT = """
INSERT INTO strategy_history (ts, best_passive_apy)
VALUES (?, ?)
ON CONFLICT(ts) DO UPDATE SET best_passive_apy=excluded.best_passive_apy
"""


async def main(db: SqliteClient | None = None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s | %(message)s")
    log = logging.getLogger("backfill-strategy")

    owns_db = db is None
    if owns_db:
        db = SqliteClient()
        await db.connect()

    rows = await db.fetch_all(_FETCH)
    # best effective passive APY per DAY. /chart timestamps aren't uniform midnight
    # (each pool has its own hour), so bucket ts to UTC midnight before taking the
    # daily max — otherwise we'd emit ~60 jagged points/day instead of one clean
    # daily best across all pools.
    _DAY = 86400
    best_by_day: dict[int, float] = defaultdict(lambda: float("-inf"))
    for ts, sb, sr, project in rows:
        day = (ts // _DAY) * _DAY
        eff = effective_supply_apy({"apyBase": sb, "apyReward": sr, "project": project})
        if eff > best_by_day[day]:
            best_by_day[day] = eff

    written = 0
    for day, best in best_by_day.items():
        if best == float("-inf"):
            continue
        await db.execute(_UPSERT, (day, best))
        written += 1

    log.info("backfilled best_passive_apy for %d days", written)

    if owns_db:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
