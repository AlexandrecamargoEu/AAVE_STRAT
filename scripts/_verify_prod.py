"""Read-only post-deploy verification on prod. Password read from VT CLAUDE.md."""
import re
import sys
from pathlib import Path

import paramiko

HOST, USER = "199.247.3.163", "root"
CRED_FILE = r"F:\codefee\Volume_tracker\CLAUDE.md"
m = re.search(r"\*\*Password:\*\*\s*(\S+)", Path(CRED_FILE).read_text(encoding="utf-8"))
if not m:
    sys.exit("password not found")

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect(HOST, username=USER, password=m.group(1), timeout=20)


def run(cmd):
    _, out, err = cli.exec_command(cmd)
    return (out.read().decode() + err.read().decode()).strip()


print("== codee/ingest log (last 5 min) ==")
print(run("journalctl -u bigdeposits --since '5 min ago' --no-pager"
          " | grep -iE 'codee|ingest|GT pools|7d|error|traceback' | tail -30") or "(none)")
print("\n== DB: GT 7d fill right now (still last tick's OLD-code write until next tick) ==")
print(run(
    "cd /opt/bigdeposits && venv/bin/python -c \""
    "import sqlite3; c=sqlite3.connect('codee/data/codee.db'); q=c.cursor();"
    "t=q.execute(\\\"SELECT COUNT(*) FROM dex_pools_snapshot WHERE source='gt' AND tvl_usd>=100000\\\").fetchone()[0];"
    "f=q.execute(\\\"SELECT COUNT(*) FROM dex_pools_snapshot WHERE source='gt' AND tvl_usd>=100000 AND volume_7d IS NOT NULL\\\").fetchone()[0];"
    "d=q.execute('SELECT COUNT(DISTINCT pool_id), COUNT(*) FROM dex_pool_volume_daily').fetchone();"
    "print('GT TVL>=100k:', t, 'total,', f, 'with 7d'); print('daily history:', d)\""))
cli.close()
