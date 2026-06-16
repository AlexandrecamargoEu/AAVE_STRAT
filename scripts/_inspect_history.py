"""Read-only: what days of daily volume history exist on prod, per GT pool."""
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
import sqlite3, time, datetime
c = sqlite3.connect("codee/data/codee.db", timeout=30)
q = c.cursor()
today = int(time.time()) // 86400
print("today day-index:", today, "=", datetime.date.fromtimestamp(today*86400).isoformat())
print("\n-- rows per day (last 9 days), how many pools reported that day --")
for day, n in q.execute("SELECT day, COUNT(*) FROM dex_pool_volume_daily WHERE day > ? GROUP BY day ORDER BY day DESC", (today-9,)):
    d = datetime.date.fromtimestamp(day*86400).isoformat()
    print("  ", d, "(day", day, "= today" + str(day-today) + "):", n, "pools")
print("\n-- days-per-pool distribution, GT pools in the snapshot --")
rows = q.execute("""SELECT cnt, COUNT(*) FROM (
  SELECT s.pool_id, COUNT(d.day) cnt FROM dex_pools_snapshot s
  LEFT JOIN dex_pool_volume_daily d ON d.pool_id=s.pool_id AND d.day > ?
  WHERE s.source='gt' GROUP BY s.pool_id) GROUP BY cnt ORDER BY cnt""", (today-7,)).fetchall()
for cnt, npools in rows:
    print("  ", cnt, "day(s):", npools, "pools")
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
