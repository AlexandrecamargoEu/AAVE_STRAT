"""One-time bulk seed of per-pool daily volume history for GT pools.

The GeckoTerminal pools API has no 7d volume (only OHLCV gives multi-day), so the
ingestor accumulates a daily-volume table and seeds each pool's prior days from
OHLCV. That seed normally trickles ~50 pools/hour (per-tick budget + rate limit).
This script seeds in one continuous pass so the 7d column fills immediately
instead of over ~5h. Idempotent (INSERT OR IGNORE) and safe to re-run; the hourly
ingestor maintains the table afterwards.

By default it seeds only pools with TVL >= MIN_TVL_USD ($100k) — the dashboard's
liquidity filter — so we don't spend the rate-limit budget on the long tail the
user can't see. Set CODEE_GT_BACKFILL_MIN_TVL=0 to seed every GT pool.

Throttle ~3.5s + 20s backoff on 429 (GT free tier). Run:
  python -m scripts.backfill_gt_7d
"""
import asyncio
import logging
import os
import time

from config.config import settings
from db.sqlite_client import SqliteClient
from sources.geckoterminal.client import GeckoTerminalClient, RateLimited

THROTTLE_S = float(os.environ.get("CODEE_GT_BACKFILL_THROTTLE", "3.5"))
BACKOFF_S = float(os.environ.get("CODEE_GT_BACKFILL_BACKOFF", "20"))
MIN_TVL_USD = float(os.environ.get("CODEE_GT_BACKFILL_MIN_TVL", "100000"))


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s | %(message)s")
    log = logging.getLogger("gt-backfill")
    db = SqliteClient()
    await db.connect()
    await db.apply_migrations()

    have = {pid: n for pid, n in await db.fetch_all(
        "SELECT pool_id, COUNT(*) FROM dex_pool_volume_daily GROUP BY pool_id")}
    pools = await db.fetch_all(
        "SELECT pool_id, volume_1d FROM dex_pools_snapshot"
        " WHERE source='gt' AND tvl_usd >= ?"
        " ORDER BY volume_1d DESC NULLS LAST", (MIN_TVL_USD,))
    todo = [pid for pid, _ in pools if have.get(pid, 0) < 7]
    log.info("GT pools (TVL >= $%.0f): %d match, %d need seeding",
             MIN_TVL_USD, len(pools), len(todo))

    seeded = 0
    async with GeckoTerminalClient(api_key=settings.CG_API_KEY) as gt:
        for pid in todo:
            try:
                _, net, addr = pid.split(":", 2)
            except ValueError:
                continue
            nap = THROTTLE_S
            try:
                candles = await gt.fetch_pool_ohlcv_day(net, addr, limit=7)
                rows = []
                for cdl in candles:
                    try:
                        rows.append((pid, int(cdl[0]) // 86400, float(cdl[5])))
                    except (TypeError, ValueError, IndexError):
                        pass
                if rows:
                    await db.executemany(
                        "INSERT OR IGNORE INTO dex_pool_volume_daily (pool_id, day, volume_usd)"
                        " VALUES (?,?,?)", rows)
                    seeded += 1
                    if seeded % 25 == 0:
                        log.info("seeded %d/%d", seeded, len(todo))
            except RateLimited:
                nap = BACKOFF_S
                log.warning("429 on %s — backing off %ss", pid, BACKOFF_S)
            except Exception as e:
                log.warning("OHLCV %s failed (%s)", pid, e)
            await asyncio.sleep(nap)

    await db.close()
    log.info("done — seeded %d pools", seeded)


if __name__ == "__main__":
    asyncio.run(main())
