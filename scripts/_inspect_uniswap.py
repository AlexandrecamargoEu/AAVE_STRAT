"""Read-only: inspect uniswap-v4 (and siblings) pools on prod."""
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
print("-- counts by project LIKE uniswap%, source, 7d fill --")
for proj, src, n, f in q.execute("""
  SELECT project, source, COUNT(*), SUM(volume_7d IS NOT NULL)
  FROM dex_pools_snapshot WHERE project LIKE 'uniswap%'
  GROUP BY project, source ORDER BY project, source"""):
    print("  ", proj, "| src=", src, "| pools=", n, "| with7d=", f)
print("\n-- sample uniswap-v4 rows --")
for r in q.execute("""SELECT pool_id, chain, symbol, source, volume_1d, volume_7d
  FROM dex_pools_snapshot WHERE project='uniswap-v4' ORDER BY volume_1d DESC NULLS LAST LIMIT 6"""):
    pid = r[0]
    days = q.execute("SELECT COUNT(*) FROM dex_pool_volume_daily WHERE pool_id=? AND day>?", (pid, today-7)).fetchone()[0]
    print("  ", r[1], r[2], "| src=", r[3], "| 1d=", r[4], "| 7d=", r[5], "| days_hist=", days)
print("\n-- is uniswap-v4 in the protocol-volume cache? --")
import json, os
p = "codee/data/cache/dex_protocol_volumes.json"
if os.path.exists(p):
    v = json.load(open(p))
    keys = [k for k in v if "uniswap" in k.lower()]
    print("  uniswap keys in cache:", keys)
    for k in keys:
        print("   ", k, v[k])
else:
    print("  cache file not found at", p)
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
