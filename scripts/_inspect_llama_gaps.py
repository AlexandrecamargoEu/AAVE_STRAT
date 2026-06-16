"""Read-only: which DefiLlama (source=llama) dex pools currently lack a 7d, by project."""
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
import sqlite3
c = sqlite3.connect("codee/data/codee.db", timeout=30)
q = c.cursor()
tot = q.execute("SELECT COUNT(*) FROM dex_pools_snapshot WHERE source='llama'").fetchone()[0]
null7 = q.execute("SELECT COUNT(*) FROM dex_pools_snapshot WHERE source='llama' AND volume_7d IS NULL").fetchone()[0]
print(f"llama dex pools: {tot} total | {null7} currently missing 7d ({100*null7//max(tot,1)}%)")
print("\n-- top projects missing 7d (will get the accumulated fallback) --")
for proj, n in q.execute("""SELECT project, COUNT(*) n FROM dex_pools_snapshot
  WHERE source='llama' AND volume_7d IS NULL GROUP BY project ORDER BY n DESC LIMIT 15"""):
    print(f"   {n:5d}  {proj}")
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
