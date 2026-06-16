"""Recompute volume_7d on prod NOW from the daily history already saved (partial
sums), instead of waiting for the next ingestor tick. Idempotent; the next tick
maintains it. Password read from VT CLAUDE.md at runtime (never on a command line).
"""
import re
import sys
from pathlib import Path

import paramiko

HOST, USER = "199.247.3.163", "root"
CRED_FILE = r"F:\codefee\Volume_tracker\CLAUDE.md"
m = re.search(r"\*\*Password:\*\*\s*(\S+)", Path(CRED_FILE).read_text(encoding="utf-8"))
if not m:
    sys.exit("password not found")

REMOTE_PY = r'''
import sqlite3, time
c = sqlite3.connect("codee/data/codee.db", timeout=30)
q = c.cursor()
today = int(time.time()) // 86400
tot = q.execute("SELECT COUNT(*) FROM dex_pools_snapshot WHERE source='gt'").fetchone()[0]
before = q.execute("SELECT COUNT(*) FROM dex_pools_snapshot WHERE source='gt' AND volume_7d IS NOT NULL").fetchone()[0]
q.execute("""UPDATE dex_pools_snapshot SET volume_7d = (
  SELECT SUM(volume_usd) FROM dex_pool_volume_daily d
  WHERE d.pool_id = dex_pools_snapshot.pool_id AND d.day > ?) WHERE source='gt'""", (today - 7,))
c.commit()
after = q.execute("SELECT COUNT(*) FROM dex_pools_snapshot WHERE source='gt' AND volume_7d IS NOT NULL").fetchone()[0]
f100 = q.execute("SELECT COUNT(*), SUM(volume_7d IS NOT NULL) FROM dex_pools_snapshot WHERE source='gt' AND tvl_usd>=100000").fetchone()
print("GT pools total:", tot, "| with 7d  before:", before, " after:", after)
print("GT TVL>=100k:", f100[0], "total,", f100[1], "now with 7d")
print("-- top 6 by 1d volume --")
for r in q.execute("SELECT symbol, project, volume_1d, volume_7d FROM dex_pools_snapshot WHERE source='gt' ORDER BY volume_1d DESC LIMIT 6"):
    print("  ", r)
c.close()
'''

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect(HOST, username=USER, password=m.group(1), timeout=20)
stdin, stdout, stderr = cli.exec_command("cd /opt/bigdeposits && venv/bin/python -")
stdin.write(REMOTE_PY)
stdin.channel.shutdown_write()
print(stdout.read().decode() + stderr.read().decode())
cli.close()
