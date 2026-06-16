"""One-off: SFTP the updated GT 7d backfill script to prod and launch it detached.

The root password is read at runtime from the VT CLAUDE.md (the documented store)
so it never appears on a command line or in the transcript. Never printed.
Run: python scripts/_deploy_backfill.py
"""
import re
import sys
import time
from pathlib import Path

import paramiko

HOST = "199.247.3.163"
USER = "root"
CRED_FILE = r"F:\codefee\Volume_tracker\CLAUDE.md"
LOCAL = r"F:\codefee\Volume_tracker\codee\scripts\backfill_gt_7d.py"
REMOTE = "/opt/bigdeposits/codee/scripts/backfill_gt_7d.py"
RUN = ("cd /opt/bigdeposits && nohup venv/bin/python -m codee.scripts.backfill_gt_7d"
       " > /tmp/gt_backfill.log 2>&1 & echo started PID $!")

m = re.search(r"\*\*Password:\*\*\s*(\S+)", Path(CRED_FILE).read_text(encoding="utf-8"))
if not m:
    sys.exit("password not found in CRED_FILE")
pw = m.group(1)

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect(HOST, username=USER, password=pw, timeout=20)
print(f"connected to {HOST}")

sftp = cli.open_sftp()
sftp.put(LOCAL, REMOTE)
print(f"uploaded -> {REMOTE}")
sftp.close()

_, out, err = cli.exec_command(RUN)
print("launch:", out.read().decode().strip(), err.read().decode().strip())

time.sleep(8)  # let it print the "N match, M need seeding" header
_, out, _ = cli.exec_command("tail -n 20 /tmp/gt_backfill.log")
print("---- /tmp/gt_backfill.log ----")
print(out.read().decode())
cli.close()
